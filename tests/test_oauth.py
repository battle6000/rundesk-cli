"""Provider-neutral OAuth state, concurrency, declarations, callback, and token confinement.

Every case here is written against a published guarantee — a sentence in `docs/commands.md`, in
`writing-skills/references/integrations.md`, or in a refusal a person is shown — and is written to
fail when that guarantee is removed rather than when the code is merely rearranged. Where a check
is subtle enough that deleting it would otherwise pass (a `bool` that is also an `int`, a stray
loopback request, a client swapped mid-consent), the case says so in its name.

Nothing here reaches the network, a real provider, or the owner's install.
"""

import contextlib
import http.client
import io
import json
import os
import socket
import struct
import tempfile
import threading
import unittest
import urllib.error
from argparse import Namespace
from pathlib import Path
from unittest import mock

import support
from rundesk.commands import env as env_command
from rundesk.commands import login
from rundesk.commands import oauth as bridge
from rundesk.core import oauth, secrets
from rundesk.skills import oauth as declarations

CAPABILITIES = {"reports": "reports.read", "sales": "sales.read"}


def declared(**changes):
    """One schema-1 declaration, as a catalog would ship it."""
    value = {"schema": 1, "provider": "example", "display_name": "Example",
             "authorization_endpoint": "https://id.example/authorize",
             "token_endpoint": "https://id.example/token",
             "identity_endpoint": "https://id.example/me", "base_scopes": ["identity"],
             "identity": {"subject": "subject", "email": "mail", "email_verified": "verified"},
             "authorization_parameters": {"prompt": "consent"}, "client_secret": True,
             "capabilities": dict(CAPABILITIES)}
    value.update(changes)
    return value


def written(at, value):
    Path(at).joinpath(declarations.DECLARED).write_text(json.dumps(value), encoding="utf-8")
    return Path(at)


def provider(fingerprint="descriptor-one", client_secret=True, capabilities=None):
    return oauth.Provider("example", "Example", "https://id.example/authorize",
                          "https://id.example/token", "https://id.example/me",
                          ("identity",), "subject", "mail", "verified", {"prompt": "consent"},
                          client_secret, dict(CAPABILITIES if capabilities is None
                                              else capabilities), fingerprint)


def authorization(subject="immutable-a", email="a@example.test", refresh="refresh-a",
                  scopes=("identity",), expires=3600):
    def authorize(_request):
        return oauth.Tokens("exchange-token", refresh, expires, tuple(scopes)), \
            oauth.Identity(subject, email)
    return authorize


def token(**changes):
    """A refresh-grant response, as the token endpoint would answer one."""
    answer = {"access_token": "short-lived", "expires_in": 60}
    answer.update(changes)
    return lambda *_args: answer


def granted(profile="", scopes=("identity", "reports.read"), **changes):
    """One connected account already holding the reports scope, so `access` only ever refreshes.

    Written down once because an account without it sends `access` to `browser_authorize` for
    real — which is a case waiting three minutes on a browser nobody opened, and the reason a suite
    like this one hangs instead of failing.
    """
    oauth.authorize(provider(), profile, authorization(scopes=scopes, **changes))


def state():
    return json.loads(secrets.value(oauth.STATE))


def stored(subject="immutable-a", profile="default"):
    return state()["providers"]["example"]["applications"][profile]["accounts"][subject]


class State(support.Isolated):
    def setUp(self):
        super().setUp()
        oauth.configure(provider(), "", "client-id", "client-secret")

    # --- what a connected account is, and when one is written ----------------------------------

    def test_multiple_accounts_survive_and_email_is_unambiguous(self):
        oauth.authorize(provider(), authorizing=authorization())
        oauth.authorize(provider(), authorizing=authorization("immutable-b", "b@example.test",
                                                              "refresh-b"))
        self.assertEqual(["a@example.test", "b@example.test"], oauth.emails(provider()))
        with self.assertRaisesRegex(oauth.Refused, "choose --email"):
            oauth.access(provider(), "reports", None)

    def test_configuring_a_second_client_over_a_first_is_refused(self):
        with self.assertRaisesRegex(oauth.Refused, "--replace-client"):
            oauth.configure(provider(), "", "other-id", "other-secret")

    def test_authorization_without_a_refresh_token_or_base_scopes_writes_nothing(self):
        for authorizing, message in ((authorization(refresh=None), "no refresh token"),
                                     (authorization(scopes=()), "every identity scope")):
            with self.subTest(message=message):
                before = secrets.value(oauth.STATE)
                with self.assertRaisesRegex(oauth.Refused, message):
                    oauth.authorize(provider(), authorizing=authorizing)
                self.assertEqual(before, secrets.value(oauth.STATE))

    def test_an_unusable_identity_is_refused_before_anything_is_written(self):
        for subject, email in (("", "a@example.test"), ("immutable-a", ""),
                               ("immutable-a", "not-an-email")):
            with self.subTest(subject=subject, email=email):
                before = secrets.value(oauth.STATE)
                with self.assertRaisesRegex(oauth.Refused, "verified identity"):
                    oauth.authorize(provider(), authorizing=authorization(subject, email))
                self.assertEqual(before, secrets.value(oauth.STATE))

    def test_unknown_capability_is_refused_and_never_reaches_the_endpoint(self):
        oauth.authorize(provider(), authorizing=authorization())
        with self.assertRaisesRegex(oauth.Refused, "no OAuth capability 'invented'"):
            oauth.access(provider(), "invented", None,
                         authorizing=lambda _r: self.fail("authorized"),
                         posting=lambda *_a: self.fail("posted"))

    def test_profile_names_are_validated_and_the_separator_is_refused(self):
        self.assertEqual("default", oauth.profile_key(""))
        self.assertEqual("WORK", oauth.profile_key("work"))
        for bad in ("1work", "work space", "work__two", "-", ""  " "):
            with self.subTest(bad=bad), self.assertRaises(oauth.Refused):
                oauth.profile_key(bad)

    # --- scope extension, and never over a newer grant -------------------------------------------

    def test_scope_extension_persists_only_after_verified_same_identity(self):
        oauth.authorize(provider(), authorizing=authorization())
        answer = oauth.access(provider(), "reports", "a@example.test",
                              authorizing=authorization(scopes=("identity", "reports.read")),
                              posting=token())
        self.assertEqual("short-lived", answer.token)
        self.assertIn("reports.read", stored()["scopes"])

    def test_extension_returning_another_account_changes_nothing(self):
        oauth.authorize(provider(), authorizing=authorization())
        before = secrets.value(oauth.STATE)
        with self.assertRaisesRegex(oauth.Refused, "different account"):
            oauth.access(provider(), "reports", "a@example.test",
                         authorizing=authorization("immutable-b", "b@example.test",
                                                   scopes=("identity", "reports.read")),
                         posting=lambda *_a: self.fail("posted"))
        self.assertEqual(before, secrets.value(oauth.STATE))

    def test_extension_that_does_not_grant_the_scope_changes_nothing(self):
        oauth.authorize(provider(), authorizing=authorization())
        before = secrets.value(oauth.STATE)
        with self.assertRaisesRegex(oauth.Refused, "requested reusable grant"):
            oauth.access(provider(), "reports", "a@example.test",
                         authorizing=authorization(scopes=("identity",)),
                         posting=lambda *_a: self.fail("posted"))
        self.assertEqual(before, secrets.value(oauth.STATE))

    def test_concurrent_extensions_same_account_refuse_stale_loser(self):
        oauth.authorize(provider(), authorizing=authorization())
        barrier, outcomes = threading.Barrier(2), []

        def extend(capability, scope):
            def consenting(_request):
                barrier.wait()
                return oauth.Tokens("exchange", "refresh-" + capability, 60,
                                    ("identity", scope)), oauth.Identity(
                                        "immutable-a", "a@example.test")
            try:
                oauth.access(provider(), capability, "a@example.test", authorizing=consenting,
                             posting=token())
                outcomes.append("ok")
            except oauth.Refused:
                outcomes.append("conflict")

        threads = [threading.Thread(target=extend, args=("reports", "reports.read")),
                   threading.Thread(target=extend, args=("sales", "sales.read"))]
        for one in threads:
            one.start()
        for one in threads:
            one.join()
        self.assertCountEqual(["ok", "conflict"], outcomes)

    # --- the client a grant belongs to ------------------------------------------------------------

    def test_a_client_replaced_during_consent_does_not_receive_the_old_client_s_grant(self):
        """The write path enforces the client, not only the read that opened the browser."""
        def consenting(_request):
            oauth.replace_client(provider(), "", "second-id", "second-secret",
                                 authorization("immutable-z", "z@example.test", "refresh-z"))
            return oauth.Tokens("exchange", "refresh-a", 60, ("identity",)), \
                oauth.Identity("immutable-a", "a@example.test")

        with self.assertRaisesRegex(oauth.Refused, "app client changed while authorization"):
            oauth.authorize(provider(), authorizing=consenting)
        self.assertEqual(["z@example.test"], oauth.emails(provider()))
        self.assertEqual("refresh-z", stored("immutable-z")["refresh_token"])

    def test_a_grant_left_by_another_client_is_refused_rather_than_spent(self):
        oauth.authorize(provider(), authorizing=authorization())

        def straying(raw):
            held = json.loads(raw)
            account = held["providers"]["example"]["applications"]["default"]["accounts"][
                "immutable-a"]
            account["client_fingerprint"] = "0" * 64
            return json.dumps(held)

        secrets.changed(oauth.STATE, straying)
        with self.assertRaisesRegex(oauth.Refused, "different OAuth app client"):
            oauth.access(provider(), "reports", "a@example.test",
                         authorizing=lambda _r: self.fail("authorized"),
                         posting=lambda *_a: self.fail("posted"))

    def test_a_descriptor_that_drifted_is_refused_on_reading_and_on_writing(self):
        with self.assertRaisesRegex(oauth.Refused, "declaration.*changed"):
            oauth.emails(provider("descriptor-two"))

        def consenting(_request):
            def drifting(raw):
                held = json.loads(raw)
                held["providers"]["example"]["applications"]["default"][
                    "descriptor_fingerprint"] = "descriptor-two"
                return json.dumps(held)

            secrets.changed(oauth.STATE, drifting)
            return oauth.Tokens("exchange", "refresh-a", 60, ("identity",)), \
                oauth.Identity("immutable-a", "a@example.test")

        with self.assertRaisesRegex(oauth.Refused, "declaration changed while authorization"):
            oauth.authorize(provider(), authorizing=consenting)

    # --- refreshing, rotating, and being told the grant is gone -----------------------------------

    def test_a_rotated_refresh_token_is_kept_over_exactly_the_one_that_was_spent(self):
        granted()
        oauth.access(provider(), "reports", "a@example.test",
                     posting=token(refresh_token="rotated-once"))
        self.assertEqual("rotated-once", stored()["refresh_token"])
        oauth.access(provider(), "reports", "a@example.test", posting=token())
        self.assertEqual("rotated-once", stored()["refresh_token"])

    def test_a_rotation_never_rolls_back_a_grant_written_while_it_was_in_flight(self):
        oauth.authorize(provider(), authorizing=authorization())

        def posting(*_args):
            oauth.authorize(provider(), authorizing=authorization(refresh="refresh-newer"))
            return {"access_token": "short-lived", "expires_in": 60,
                    "refresh_token": "rotated-late"}

        oauth.access(provider(), "reports", "a@example.test",
                     authorizing=authorization(scopes=("identity", "reports.read")),
                     posting=posting)
        self.assertEqual("refresh-newer", stored()["refresh_token"])

    def test_a_revoked_grant_is_told_apart_from_a_bad_network_and_names_the_command(self):
        oauth.configure(provider(), "work", "work-id", "work-secret")
        granted("work")

        def revoked(*_args):
            raise oauth.Revoked("the stored authorization is no longer accepted (invalid_grant)")

        with self.assertRaisesRegex(oauth.Revoked, "rundesk login example --profile work"):
            oauth.access(provider(), "reports", "a@example.test", "work", posting=revoked)

        def broken(*_args):
            raise oauth.Refused("the OAuth credential request could not be completed")

        with self.assertRaises(oauth.Refused) as caught:
            oauth.access(provider(), "reports", "a@example.test", "work", posting=broken)
        self.assertNotIsInstance(caught.exception, oauth.Revoked)
        self.assertNotIn("rundesk login", str(caught.exception))
        self.assertEqual("refresh-a", stored(profile="WORK")["refresh_token"])

    def test_a_refresh_answer_that_is_not_a_usable_token_is_refused(self):
        granted()
        for answer in ({"expires_in": 60}, {"access_token": "", "expires_in": 60},
                       {"access_token": "short", "expires_in": True},
                       {"access_token": "short", "expires_in": 0},
                       {"access_token": "short", "expires_in": "3.6e3"},
                       {"access_token": "short"}):
            with self.subTest(answer=answer), \
                    self.assertRaisesRegex(oauth.Refused, "usable access token"):
                oauth.access(provider(), "reports", "a@example.test",
                             posting=lambda *_a, held=answer: held)

    def test_an_integral_string_expiry_is_accepted_and_bounded(self):
        granted()
        answer = oauth.access(provider(), "reports", "a@example.test",
                              posting=token(expires_in="3600"))
        self.assertGreater(answer.expires_at, 0)
        with self.assertRaisesRegex(oauth.Refused, "usable access token"):
            oauth.access(provider(), "reports", "a@example.test",
                         posting=token(expires_in=str(oauth.MAX_SECONDS + 1)))

    # --- replacing a client ------------------------------------------------------------------------

    def test_failed_client_replacement_preserves_state_byte_for_byte(self):
        oauth.authorize(provider(), authorizing=authorization())
        before = secrets.value(oauth.STATE)
        with self.assertRaisesRegex(oauth.Refused, "complete reusable"):
            oauth.replace_client(provider(), "", "new-id", "new-secret",
                                 authorization(refresh=None))
        self.assertEqual(before, secrets.value(oauth.STATE))

    def test_an_incomplete_replacement_client_never_opens_a_browser(self):
        for client_id, client_secret in (("", "new-secret"), ("   ", "new-secret"),
                                         ("new-id", None)):
            with self.subTest(client_id=client_id), \
                    self.assertRaisesRegex(oauth.Refused, "incomplete"):
                oauth.replace_client(provider(), "", client_id, client_secret,
                                     lambda _r: self.fail("authorized"))

    def test_successful_client_replacement_discards_only_that_profile_grants(self):
        oauth.authorize(provider(), authorizing=authorization())
        oauth.configure(provider(), "work", "work-id", "work-secret")
        oauth.authorize(provider(), "work", authorization("work-sub", "work@example.test",
                                                          "work-refresh"))
        oauth.replace_client(provider(), "", "new-id", "new-secret",
                             authorization("new-sub", "new@example.test", "new-refresh"))
        self.assertEqual(["new@example.test"], oauth.emails(provider()))
        self.assertEqual(["work@example.test"], oauth.emails(provider(), "work"))

    # --- what `rundesk login` does and does not do --------------------------------------------------

    def test_client_replacement_preview_does_not_prompt_or_change_state(self):
        oauth.authorize(provider(), authorizing=authorization())
        before = secrets.value(oauth.STATE)
        shown = io.StringIO()
        with mock.patch.object(declarations, "named", return_value=provider()), \
                contextlib.redirect_stderr(shown):
            result = login.cmd_login(
                Namespace(provider="example", profile="", replace_client=True, confirm=False),
                asking=lambda _prompt: self.fail("prompted"))
        self.assertNotEqual(0, result)
        self.assertIn("1 connected account grant(s)", shown.getvalue())
        self.assertIn("--confirm", shown.getvalue())
        self.assertEqual(before, secrets.value(oauth.STATE))

    def test_confirm_without_replace_client_is_refused(self):
        shown = io.StringIO()
        with mock.patch.object(declarations, "named", return_value=provider()), \
                contextlib.redirect_stderr(shown):
            result = login.cmd_login(
                Namespace(provider="example", profile="", replace_client=False, confirm=True),
                asking=lambda _prompt: self.fail("prompted"))
        self.assertNotEqual(0, result)
        self.assertIn("--confirm is only used with --replace-client", shown.getvalue())

    def test_a_closed_or_empty_stdin_refuses_without_a_traceback(self):
        """`env.typed` answers `None` for every way there is to have nothing typed."""
        for said in (None, "", "   "):
            with self.subTest(said=said):
                shown = io.StringIO()
                with mock.patch.object(declarations, "named", return_value=provider()), \
                        mock.patch.object(env_command, "typed", return_value=said), \
                        contextlib.redirect_stderr(shown):
                    result = login.cmd_login(Namespace(provider="example", profile="new",
                                                       replace_client=False, confirm=False))
                self.assertNotEqual(0, result)
                self.assertIn("no OAuth client ID was given", shown.getvalue())

    def test_a_secret_is_asked_for_only_when_the_declaration_requires_one(self):
        asked = []

        def asking(prompt):
            asked.append(prompt)
            return "typed-value"

        with mock.patch.object(declarations, "named",
                               return_value=provider(client_secret=False)), \
                contextlib.redirect_stdout(io.StringIO()):
            result = login.cmd_login(
                Namespace(provider="example", profile="fresh", replace_client=False,
                          confirm=False),
                authorizing=authorization("fresh-sub", "fresh@example.test"), asking=asking)
        self.assertEqual(0, result)
        self.assertEqual(1, len(asked))
        self.assertNotIn("secret", asked[0])

    def test_an_unknown_provider_is_refused_before_anything_is_asked_for(self):
        shown = io.StringIO()
        with mock.patch.object(declarations.library, "every", return_value=[]), \
                contextlib.redirect_stderr(shown):
            result = login.cmd_login(Namespace(provider="nobody", profile="",
                                               replace_client=False, confirm=False),
                                     asking=lambda _prompt: self.fail("prompted"))
        self.assertNotEqual(0, result)
        self.assertIn("no installed OAuth provider called 'nobody'", shown.getvalue())

    # --- the private bridge, end to end -------------------------------------------------------------

    def test_the_bridge_answers_accounts_and_access_over_the_socket_only(self):
        granted()
        shown = io.StringIO()
        for args, expected in (
                (Namespace(oauth_action="accounts", provider="example", profile="",
                           response_fd=None), "accounts"),
                (Namespace(oauth_action="access", provider="example", capability="reports",
                           email="a@example.test", profile="", response_fd=None), "access_token")):
            with self.subTest(expected=expected):
                reader, writer = socket.socketpair()
                args.response_fd = writer.fileno()
                try:
                    with mock.patch.object(bridge.declarations, "named",
                                           return_value=provider()), \
                            contextlib.redirect_stdout(shown):
                        self.assertEqual(0, bridge.cmd_oauth(args, posting=token()))
                    answer = oauth.read_frame(reader.fileno())
                finally:
                    reader.close()
                    writer.close()
                self.assertTrue(answer["ok"])
                self.assertIn(expected, answer)
        self.assertNotIn("short-lived", shown.getvalue())

    def test_a_bridge_refusal_is_framed_and_never_prints_the_reason_to_stdout(self):
        reader, writer = socket.socketpair()
        shown, said = io.StringIO(), io.StringIO()
        try:
            with mock.patch.object(bridge.declarations, "named", return_value=provider()), \
                    contextlib.redirect_stdout(shown), contextlib.redirect_stderr(said):
                result = bridge.cmd_oauth(Namespace(
                    oauth_action="access", provider="example", capability="invented", email=None,
                    profile="", response_fd=writer.fileno()))
            answer = oauth.read_frame(reader.fileno())
        finally:
            reader.close()
            writer.close()
        self.assertNotEqual(0, result)
        self.assertIs(False, answer["ok"])
        self.assertIn("invented", answer["error"])
        self.assertEqual("", shown.getvalue())


class Reserved(support.Isolated):
    """`RUNDESK_OAUTH_STATE` is rundesk's own, and the four public `env` verbs may not reach it."""

    def setUp(self):
        super().setUp()
        oauth.configure(provider(), "", "client-id", "client-secret")
        secrets.stated("ORDINARY_TOKEN", "kept-for-a-channel")

    def test_the_broker_document_is_not_listed_set_unset_or_checked(self):
        for what, expect in (("list", "not-listed"), ("check", "refused"), ("set", "refused"),
                             ("unset", "refused")):
            with self.subTest(what=what):
                shown, said = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(said):
                    result = env_command.cmd_env(Namespace(what=what, key=oauth.STATE))
                if expect == "not-listed":
                    self.assertEqual(0, result)
                    self.assertIn("ORDINARY_TOKEN", shown.getvalue())
                    self.assertNotIn(oauth.STATE, shown.getvalue())
                else:
                    self.assertNotEqual(0, result)
                    self.assertIn("kept by rundesk itself", said.getvalue())
        self.assertIsNotNone(secrets.value(oauth.STATE))

    def test_no_write_path_at_all_may_land_on_a_reserved_name(self):
        for writing in (lambda: secrets.stated(oauth.STATE, "overwritten"),
                        lambda: secrets.cleared(oauth.STATE)):
            with self.subTest(writing=writing), \
                    self.assertRaisesRegex(secrets.Refused, "kept by rundesk itself"):
                writing()
        self.assertEqual(["client-id"],
                         [app["client_id"] for app in
                          state()["providers"]["example"]["applications"].values()])

    def test_an_ordinary_value_is_still_listed_set_and_emptied(self):
        shown = io.StringIO()
        with contextlib.redirect_stdout(shown):
            self.assertEqual(0, env_command.cmd_env(Namespace(what="list")))
        self.assertIn("ORDINARY_TOKEN", shown.getvalue())
        secrets.cleared("ORDINARY_TOKEN")
        self.assertIsNone(secrets.value("ORDINARY_TOKEN"))


class Protocol(unittest.TestCase):
    def test_frame_uses_anonymous_socket_and_version(self):
        reader, writer = socket.socketpair()
        try:
            oauth.write_frame(writer.fileno(), {"ok": True})
            answer = oauth.read_frame(reader.fileno())
        finally:
            reader.close()
            writer.close()
        self.assertTrue(answer["ok"])
        self.assertEqual(oauth.PROTOCOL, answer["version"])

    def test_regular_file_is_refused(self):
        with tempfile.TemporaryFile() as held, self.assertRaisesRegex(oauth.Refused, "socket"):
            oauth.write_frame(held.fileno(), {"ok": True})

    def test_stdio_and_a_closed_descriptor_are_refused(self):
        for descriptor in (0, 1, 2, -1):
            with self.subTest(descriptor=descriptor), self.assertRaises(oauth.Refused):
                oauth.write_frame(descriptor, {"ok": True})
        spare = os.dup(1)
        os.close(spare)
        with self.assertRaisesRegex(oauth.Refused, "not an open socket"):
            oauth.write_frame(spare, {"ok": True})

    def test_a_named_pipe_is_refused(self):
        with tempfile.TemporaryDirectory() as raw:
            fifo = Path(raw) / "named"
            os.mkfifo(str(fifo))
            descriptor = os.open(str(fifo), os.O_RDWR | os.O_NONBLOCK)
            try:
                with self.assertRaisesRegex(oauth.Refused, "socket"):
                    oauth.write_frame(descriptor, {"ok": True})
            finally:
                os.close(descriptor)

    def test_a_named_unix_socket_is_refused(self):
        with tempfile.TemporaryDirectory() as raw:
            path = str(Path(raw) / "bound")
            listening = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            reaching = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                listening.bind(path)
                listening.listen(1)
                reaching.connect(path)
                accepted, _ = listening.accept()
                try:
                    with self.assertRaisesRegex(oauth.Refused, "anonymous"):
                        oauth.write_frame(reaching.fileno(), {"ok": True})
                finally:
                    accepted.close()
            finally:
                listening.close()
                reaching.close()

    def test_unknown_version_truncation_and_oversize_are_refused(self):
        for body, message in ((b'{"version":9}', "version"), (b'[1]', "version"),
                              (b"{", "ended early"), (b"\xff\xfe", "malformed")):
            with self.subTest(body=body):
                reader, writer = socket.socketpair()
                try:
                    length = len(body) + (1 if body == b"{" else 0)
                    writer.sendall(struct.pack(">I", length) + body)
                    writer.shutdown(socket.SHUT_WR)
                    with self.assertRaisesRegex(oauth.Refused, message):
                        oauth.read_frame(reader.fileno())
                finally:
                    reader.close()
                    writer.close()
        reader, writer = socket.socketpair()
        try:
            writer.sendall(struct.pack(">I", oauth.MAX_FRAME + 1))
            with self.assertRaisesRegex(oauth.Refused, "too large"):
                oauth.read_frame(reader.fileno())
        finally:
            reader.close()
            writer.close()
        reader, writer = socket.socketpair()
        try:
            with self.assertRaisesRegex(oauth.Refused, "too large"):
                oauth.write_frame(writer.fileno(), {"value": "x" * (oauth.MAX_FRAME + 1)})
        finally:
            reader.close()
            writer.close()

    def test_a_peer_that_never_writes_is_refused_at_the_read_deadline(self):
        reader, writer = socket.socketpair()
        try:
            with self.assertRaisesRegex(oauth.Refused, "deadline"):
                oauth.read_frame(reader.fileno(), timeout=.05)
        finally:
            reader.close()
            writer.close()

    def test_a_peer_that_never_reads_is_refused_at_the_write_deadline(self):
        reader, writer = socket.socketpair()
        writer.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1024)
        try:
            with self.assertRaisesRegex(oauth.Refused, "deadline"):
                oauth.write_frame(writer.fileno(), {"value": "x" * 65000}, timeout=.01)
        finally:
            reader.close()
            writer.close()


class Declaration(unittest.TestCase):
    def test_strict_declarative_schema(self):
        with tempfile.TemporaryDirectory() as raw:
            read = declarations.read(written(raw, declared()))
        self.assertEqual("example", read.provider)
        self.assertEqual(("identity",), read.base_scopes)
        self.assertEqual(CAPABILITIES, dict(read.capabilities))

    def test_every_way_a_declaration_can_be_wrong_is_refused(self):
        oversized = declared()
        oversized["display_name"] = "x" * (declarations.MAX_TEXT + 1)
        too_many = declared(capabilities={f"cap-{one}": "scope" for one in
                                          range(declarations.MAX_ITEMS + 1)})
        missing, unknown = declared(), declared()
        missing.pop("identity")
        unknown["surprise"] = True
        for name, value in (
                ("missing field", missing),
                ("unknown field", unknown),
                ("wrong schema", declared(schema=2)),
                ("wrong type", declared(client_secret="yes")),
                ("no capabilities", declared(capabilities={})),
                ("duplicate scope", declared(base_scopes=["identity", "identity"])),
                ("empty scopes", declared(base_scopes=[])),
                ("insecure endpoint", declared(token_endpoint="http://id.example/token")),
                ("endpoint credentials",
                 declared(token_endpoint="https://who:what@id.example/token")),
                ("endpoint query", declared(authorization_endpoint="https://id.example/a?x=1")),
                ("endpoint fragment", declared(identity_endpoint="https://id.example/me#f")),
                ("overridden mechanic", declared(authorization_parameters={"scope": "injected"})),
                ("overridden redirect",
                 declared(authorization_parameters={"redirect_uri": "http://elsewhere"})),
                ("bad provider id", declared(provider="Example")),
                ("bad capability id", declared(capabilities={"Reports": "reports.read"})),
                ("empty capability scope", declared(capabilities={"reports": "  "})),
                ("wrong identity shape", declared(identity={"subject": "sub"})),
                ("oversized text", oversized),
                ("too many capabilities", too_many)):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as raw:
                with self.assertRaises(declarations.Refused):
                    declarations.read(written(raw, value))

    def test_an_oversized_or_unparseable_file_is_refused_without_reading_it_whole(self):
        with tempfile.TemporaryDirectory() as raw:
            at = Path(raw)
            at.joinpath(declarations.DECLARED).write_text(
                "x" * (declarations.MAX_BYTES + 1), encoding="utf-8")
            with self.assertRaisesRegex(declarations.Refused, "larger than"):
                declarations.read(at)
            at.joinpath(declarations.DECLARED).write_text("not json", encoding="utf-8")
            with self.assertRaisesRegex(declarations.Refused, "not readable JSON"):
                declarations.read(at)

    def test_only_the_display_name_may_change_without_being_drift(self):
        with tempfile.TemporaryDirectory() as raw:
            settled = declarations.read(written(raw, declared())).fingerprint
            self.assertEqual(settled,
                             declarations.read(written(raw, declared(
                                 display_name="Example, renamed"))).fingerprint)
            for name, value in (
                    ("token endpoint", declared(token_endpoint="https://other.example/token")),
                    ("base scopes", declared(base_scopes=["identity", "extra"])),
                    ("identity field", declared(identity={"subject": "sub", "email": "mail",
                                                          "email_verified": "verified"})),
                    ("parameters", declared(authorization_parameters={"prompt": "none"})),
                    ("client secret", declared(client_secret=False)),
                    ("capability scope", declared(capabilities={"reports": "reports.write",
                                                                "sales": "sales.read"})),
                    ("new capability", declared(capabilities={**CAPABILITIES,
                                                              "extra": "extra.read"})),
                    ("provider id", declared(provider="example-two"))):
                with self.subTest(name=name):
                    self.assertNotEqual(settled,
                                        declarations.read(written(raw, value)).fingerprint)

    def test_zero_one_and_ambiguous_provider_discovery(self):
        with mock.patch.object(declarations.library, "every", return_value=[]):
            self.assertEqual([], declarations.every())
            with self.assertRaisesRegex(declarations.Refused, "available: none"):
                declarations.named("example")
        with tempfile.TemporaryDirectory() as raw:
            at = written(raw, declared())
            one = declarations.library.Skill("catalog-a", "one", at, "one")
            two = declarations.library.Skill("catalog-b", "two", at, "two")
            with mock.patch.object(declarations.library, "every", return_value=[one]):
                self.assertEqual(["example"], [item.provider for item in declarations.every()])
                self.assertEqual("example", declarations.named("example").provider)
            with mock.patch.object(declarations.library, "every", return_value=[one, two]):
                self.assertEqual([], declarations.every())
                with self.assertRaisesRegex(declarations.Refused, "declared by both"):
                    declarations.named("example")

    def test_one_unreadable_declaration_does_not_deny_every_other_provider(self):
        with tempfile.TemporaryDirectory() as good, tempfile.TemporaryDirectory() as bad:
            fine = declarations.library.Skill(
                "catalog-a", "fine", written(good, declared()), "fine")
            Path(bad).joinpath(declarations.DECLARED).write_text("{", encoding="utf-8")
            broken = declarations.library.Skill("catalog-b", "broken", Path(bad), "broken")
            with mock.patch.object(declarations.library, "every", return_value=[fine, broken]):
                self.assertEqual(["example"], [one.provider for one in declarations.every()])
                self.assertEqual("example", declarations.named("example").provider)
                with self.assertRaisesRegex(declarations.Refused, "could not be read") as caught:
                    declarations.named("absent")
        self.assertIn("catalog-b/broken", str(caught.exception))

    def test_installation_still_refuses_a_declaration_outright(self):
        with tempfile.TemporaryDirectory() as raw:
            at = Path(raw)
            self.assertIsNone(declarations.trouble_with(at))
            at.joinpath(declarations.DECLARED).write_text("{", encoding="utf-8")
            self.assertIn("not readable JSON", declarations.trouble_with(at) or "")
            written(raw, declared())
            self.assertIsNone(declarations.trouble_with(at))


class CallbackAndTokens(unittest.TestCase):
    def test_token_shape_and_verified_identity_are_strict(self):
        for name, raw in (("string expiry", {"access_token": "short", "expires_in": "later"}),
                          ("boolean expiry", {"access_token": "short", "expires_in": True}),
                          ("zero expiry", {"access_token": "short", "expires_in": 0}),
                          ("no token", {"expires_in": 60}),
                          ("token is not a string", {"access_token": 7, "expires_in": 60})):
            with self.subTest(name=name), \
                    self.assertRaisesRegex(oauth.Refused, "malformed token"):
                oauth._tokens(provider(), raw)
        with self.assertRaisesRegex(oauth.Refused, "malformed refresh"):
            oauth._tokens(provider(), {"access_token": "s", "expires_in": 60, "refresh_token": ""})
        self.assertEqual(3600, oauth._tokens(
            provider(), {"access_token": "s", "expires_in": "3600"}).expires_in)
        with self.assertRaisesRegex(oauth.Refused, "verified identity"):
            oauth._valid_identity(provider(), oauth.Identity("", "not-an-email"))

    def test_an_answered_refusal_is_told_apart_from_a_broken_network(self):
        for body, expected in ((b'{"error":"invalid_grant"}', oauth.Revoked),
                               (b'{"error":"invalid_token"}', oauth.Revoked),
                               (b'{"error":"rate_limited"}', oauth.Refused),
                               (b'{"error":"NOT a code"}', oauth.Refused),
                               (b'not json', oauth.Refused)):
            with self.subTest(body=body):
                trouble = urllib.error.HTTPError(
                    "https://id.example/token", 400, "Bad Request", {}, io.BytesIO(body))
                refusal = oauth._refusal(trouble)
                self.assertIsInstance(refusal, expected)
                if expected is oauth.Refused:
                    self.assertNotIsInstance(refusal, oauth.Revoked)

    def test_an_endpoint_answer_reaches_the_caller_as_the_refusal_it_deserves(self):
        """`_refusal` decides, but only if `_opened` actually routes an `HTTPError` through it."""
        for body, expected in ((b'{"error":"invalid_grant"}', oauth.Revoked),
                               (b'{"error":"rate_limited"}', oauth.Refused)):
            with self.subTest(body=body):
                trouble = urllib.error.HTTPError(
                    "https://id.example/token", 400, "Bad Request", {}, io.BytesIO(body))
                opener = mock.Mock()
                opener.open.side_effect = trouble
                with mock.patch.object(oauth.urllib.request, "build_opener",
                                       return_value=opener), \
                        self.assertRaises(expected) as caught:
                    oauth.post_json("https://id.example/token", {"grant_type": "refresh_token"})
                if expected is oauth.Refused:
                    self.assertNotIsInstance(caught.exception, oauth.Revoked)
        opener = mock.Mock()
        opener.open.side_effect = urllib.error.URLError("unreachable")
        with mock.patch.object(oauth.urllib.request, "build_opener", return_value=opener), \
                self.assertRaises(oauth.Refused) as caught:
            oauth.post_json("https://id.example/token", {"grant_type": "refresh_token"})
        self.assertNotIsInstance(caught.exception, oauth.Revoked)
        self.assertIn("could not be completed", str(caught.exception))

    def test_an_unverified_email_never_becomes_a_connected_account(self):
        request = oauth.Authorization(provider(), "client-id", "client-secret", ("identity",))
        answered = {"access_token": "exchange", "expires_in": 3600, "refresh_token": "r",
                    "scope": "identity"}
        for name, who in (("false", {"subject": "s", "mail": "a@example.test",
                                     "verified": False}),
                          ("absent", {"subject": "s", "mail": "a@example.test"}),
                          ("a truthy string", {"subject": "s", "mail": "a@example.test",
                                               "verified": "true"}),
                          ("the number one", {"subject": "s", "mail": "a@example.test",
                                              "verified": 1})):
            with self.subTest(name=name):
                with mock.patch.object(oauth, "_callback_server",
                                       return_value=_Server({"code": "c", "state": "s"})), \
                        mock.patch.object(oauth.webbrowser, "open", return_value=True), \
                        self.assertRaisesRegex(oauth.Refused, "did not verify"):
                    oauth.browser_authorize(request, posting=lambda *_a: answered,
                                            getting=lambda *_a, held=who: held)
        with mock.patch.object(oauth, "_callback_server",
                               return_value=_Server({"code": "c", "state": "s"})), \
                mock.patch.object(oauth.webbrowser, "open", return_value=True):
            tokens, identity = oauth.browser_authorize(
                request, posting=lambda *_a: answered,
                getting=lambda *_a: {"subject": "s", "mail": "a@example.test", "verified": True})
        self.assertEqual("r", tokens.refresh)
        self.assertEqual("a@example.test", identity.email)

    def test_a_credential_request_that_redirects_is_refused(self):
        with self.assertRaisesRegex(oauth.Refused, "redirected"):
            oauth._NoRedirect().redirect_request(None, None, 302, "found", {}, "https://elsewhere")

    def test_decline_timeout_and_browser_fallback_are_refused_safely(self):
        request = oauth.Authorization(provider(), "client-id", "client-secret", ("identity",))
        for result, message in (({"error": "declined", "state": "s"}, "declined"),
                                (None, "timed out")):
            with self.subTest(message=message):
                with mock.patch.object(oauth, "_callback_server", return_value=_Server(result)), \
                        mock.patch.object(oauth, "CALLBACK_SECONDS", .05), \
                        mock.patch.object(oauth.webbrowser, "open", return_value=True), \
                        self.assertRaisesRegex(oauth.Refused, message):
                    oauth.browser_authorize(request)
        shown = io.StringIO()
        with mock.patch.object(oauth, "_callback_server", return_value=_Server({"error": "no"})), \
                mock.patch.object(oauth, "CALLBACK_SECONDS", .05), \
                mock.patch.object(oauth.webbrowser, "open", return_value=False), \
                contextlib.redirect_stdout(shown), self.assertRaises(oauth.Refused):
            oauth.browser_authorize(request)
        self.assertIn(provider().authorization_endpoint, shown.getvalue())
        self.assertNotIn("client-secret", shown.getvalue())

    def test_a_callback_page_never_echoes_what_it_was_sent(self):
        with _Loopback("/random", "expected") as held:
            rejected = held.get("/random?state=wrong&code=must-not-echo")
            accepted = held.get("/random?code=secret&state=expected")
            answer = held.result()
        self.assertEqual(400, rejected.status)
        self.assertIn("Authorization rejected", rejected.body)
        self.assertNotIn("must-not-echo", rejected.body)
        self.assertEqual(200, accepted.status)
        self.assertIn("Authorization received", accepted.body)
        self.assertIn("window.close", accepted.body)
        self.assertNotIn("secret", accepted.body)
        self.assertEqual("no-store", accepted.headers["Cache-Control"])
        self.assertEqual({"code": "secret", "state": "expected"}, answer)

    def test_stray_local_requests_never_end_the_wait_and_the_real_callback_still_arrives(self):
        """A prefetch, a scan, a wrong `state`, a POST: none of them is a declined login."""
        with _Loopback("/random", "expected") as held:
            for path in ("/", "/favicon.ico", "/random", "/random?state=wrong&code=c",
                         "/random?state=expected&code=c&extra=1",
                         "/random?state=expected&code=c&code=d",
                         # A parameter given twice is ambiguous even where every name is one the
                         # flow allows, and the allowlist alone would let this one through.
                         "/random?state=expected&error=denied&error_description=a"
                         "&error_description=b",
                         # The path is random for the same reason the state is: another local
                         # program guessing one of the two must not be enough.
                         "/other?state=expected&code=c",
                         "/random/deeper?state=expected&code=c"):
                self.assertEqual(400, held.get(path).status, path)
            self.assertEqual(405, held.post("/random?state=expected&code=c").status)
            self.assertEqual(200, held.get("/random?state=expected&code=real").status)
            answer = held.result()
        self.assertEqual({"code": "real", "state": "expected"}, answer)

    def test_an_authenticated_decline_does_end_the_wait(self):
        with _Loopback("/random", "expected") as held:
            self.assertEqual(200, held.get(
                "/random?state=expected&error=access_denied").status)
            answer = held.result()
        self.assertEqual({"state": "expected", "error": "access_denied"}, answer)

    def test_a_wait_nobody_answers_ends_at_its_deadline(self):
        with mock.patch.object(oauth, "CALLBACK_SECONDS", .05):
            server = oauth._callback_server("/random", "expected")
            try:
                self.assertIsNone(oauth._served(server))
            finally:
                server.server_close()


class _Loopback:
    """A real callback server on a real loopback port, waited on exactly as a login waits."""

    def __init__(self, path, state):
        self.server = oauth._callback_server(path, state)
        self.answer = None

    def __enter__(self):
        self.waiting = threading.Thread(target=self._wait)
        self.waiting.start()
        return self

    def _wait(self):
        with mock.patch.object(oauth, "CALLBACK_SECONDS", 20):
            self.answer = oauth._served(self.server)

    def get(self, path):
        return self._said("GET", path)

    def post(self, path):
        return self._said("POST", path)

    def _said(self, method, path):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        try:
            connection.request(method, path)
            response = connection.getresponse()
            return _Said(response.status, response.read().decode(), response.headers)
        finally:
            connection.close()

    def result(self):
        self.waiting.join(timeout=30)
        return self.answer

    def __exit__(self, *_trouble):
        self.waiting.join(timeout=30)
        self.server.server_close()
        return False


class _Said:
    def __init__(self, status, body, headers):
        self.status, self.body, self.headers = status, body, headers


class _Server:
    """A callback server that has already decided, for the paths that never reach a socket."""

    def __init__(self, result):
        self.server_port, self.result, self.timeout = 12345, result, None

    def handle_request(self):
        return None

    def server_close(self):
        return None


if __name__ == "__main__":
    unittest.main()
