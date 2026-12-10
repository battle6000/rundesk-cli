"""Provider-neutral OAuth2/OIDC mechanics and sealed grant state.

Catalogs declare providers; this module executes no catalog code and knows no vendor names,
endpoints, scopes, capabilities, or identity field spellings.
"""

import base64
import contextlib
import hashlib
import hmac
import http.server
import json
import os
import re
import secrets as randomness
import select
import socket
import stat
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Tuple

from rundesk.core import secrets

#: The one sealed name this whole document lives under. Named by `core.secrets` because that is
#: the module deciding which names the public verbs may not touch, and a second spelling here is
#: the one that would drift out of that list unnoticed.
STATE = secrets.RESERVED_OAUTH
VERSION = 1
PROTOCOL = 1
MAX_FRAME = 65536
WRITE_SECONDS = 5.0
READ_SECONDS = 30.0
CALLBACK_SECONDS = 180

#: The longest life this believes of an access token. A year is already far past every provider's,
#: and a bound keeps `time.time() + expires` an ordinary number rather than a date in the year
#: 300 million that every later comparison then treats as valid.
MAX_SECONDS = 366 * 24 * 60 * 60
RESERVED_AUTH = {
    "client_id", "redirect_uri", "response_type", "scope", "state", "code_challenge",
    "code_challenge_method",
}

#: An OAuth error code as RFC 6749 spells one, matched rather than trusted: it is quoted back to a
#: person, so it may not carry an endpoint's arbitrary bytes into a terminal.
_ERROR_CODE = re.compile(r"[a-z][a-z0-9_]{0,63}")

#: `expires_in` as an integral string, which the supported provider contract permits. Matched
#: rather than coerced, so no other numeric spelling — a sign, a float, a unicode digit — gets in.
_DIGITS = re.compile(r"[0-9]{1,10}")

#: The error codes that mean the stored grant itself is gone. A person who sees one of these has to
#: sign in again; every other failure is worth retrying with the grant that is already held.
_GONE = frozenset({"invalid_grant", "invalid_token"})


class Refused(Exception):
    """A request that cannot safely produce, persist, or release an OAuth grant."""


class Revoked(Refused):
    """The stored grant is no longer accepted, which is a different answer from a bad network.

    A refusal a person can act on: the endpoint answered, and what it said was that this account's
    refresh token has been revoked or has expired. Nothing is deleted on the strength of it — the
    remedy is a fresh `rundesk login`, and quietly discarding a grant on a provider's say-so would
    turn one bad answer into an account nobody can get back.
    """


@dataclass(frozen=True)
class Provider:
    """One validated, declarative catalog provider."""

    provider: str
    display_name: str
    authorization_endpoint: str
    token_endpoint: str
    identity_endpoint: str
    base_scopes: Tuple[str, ...]
    subject_field: str
    email_field: str
    verified_field: str
    authorization_parameters: Mapping[str, str]
    client_secret: bool
    capabilities: Mapping[str, str]
    fingerprint: str


class Tokens(NamedTuple):
    access: str
    refresh: Optional[str]
    expires_in: int
    scopes: Tuple[str, ...]


class Identity(NamedTuple):
    subject: str
    email: str


class Access(NamedTuple):
    token: str
    email: str
    subject: str
    expires_at: int


@dataclass(frozen=True)
class Authorization:
    provider: Provider
    client_id: str
    client_secret: Optional[str]
    scopes: Tuple[str, ...]


Authorizing = Callable[[Authorization], Tuple[Tokens, Identity]]
Posting = Callable[[str, Mapping[str, str]], Mapping[str, object]]
Getting = Callable[[str, str], Mapping[str, object]]


def configured(provider: Provider, profile: str = "") -> bool:
    """Whether one app profile holds a client usable with this exact descriptor."""
    key = profile_key(profile)
    app = _application(provider, key)
    return bool(app and app.get("client_id") and
                (not provider.client_secret or app.get("client_secret")))


def configure(provider: Provider, profile: str, client_id: str,
              client_secret: Optional[str]) -> None:
    """Persist one app client without ever taking either value through argv."""
    if not client_id.strip():
        raise Refused("the OAuth client ID cannot be empty")
    if provider.client_secret and not client_secret:
        raise Refused("this provider requires an OAuth client secret")
    key = profile_key(profile)

    def changing(raw: Optional[str]) -> str:
        held = _document_from(raw)
        providers = dict(held["providers"])
        theirs = _under(providers, provider.provider)
        applications = _under(theirs, "applications")
        if _under(applications, key):
            raise Refused("an OAuth app client is already configured; use --replace-client to "
                          "rotate it deliberately")
        applications[key] = {
            "client_id": client_id.strip(), "client_secret": client_secret,
            "descriptor_fingerprint": provider.fingerprint,
            "accounts": {},
        }
        theirs["applications"] = applications
        providers[provider.provider] = theirs
        return _encoded({"version": VERSION, "providers": providers})

    secrets.changed(STATE, changing)


def account_count(provider: Provider, profile: str = "") -> int:
    return len(_accounts(provider, profile_key(profile)))


def replace_client(provider: Provider, profile: str, client_id: str,
                   client_secret: Optional[str], authorizing: Optional[Authorizing] = None) -> str:
    """Validate a replacement client first, then atomically replace only its app profile."""
    if not client_id.strip() or (provider.client_secret and not client_secret):
        raise Refused("the replacement OAuth app client is incomplete")
    key = profile_key(profile)
    tokens, identity = (authorizing or browser_authorize)(Authorization(
        provider, client_id.strip(), client_secret, provider.base_scopes))
    _valid_identity(provider, identity)
    if not tokens.refresh or not set(provider.base_scopes).issubset(tokens.scopes):
        raise Refused("the replacement client did not return a complete reusable identity grant")
    fingerprint = _fingerprint(client_id.strip())
    account = {"subject": identity.subject, "email": identity.email,
               "refresh_token": tokens.refresh, "scopes": sorted(set(tokens.scopes)),
               "client_fingerprint": fingerprint}

    def replacing(raw: Optional[str]) -> str:
        held = _document_from(raw)
        providers = dict(held["providers"])
        theirs = _under(providers, provider.provider)
        applications = _under(theirs, "applications")
        applications[key] = {"client_id": client_id.strip(), "client_secret": client_secret,
                             "descriptor_fingerprint": provider.fingerprint,
                             "accounts": {identity.subject: account}}
        theirs["applications"], providers[provider.provider] = applications, theirs
        return _encoded({"version": VERSION, "providers": providers})

    secrets.changed(STATE, replacing)
    return identity.email


def emails(provider: Provider, profile: str = "") -> List[str]:
    key, _, _, _ = _client(provider, profile)
    return sorted(str(one["email"]) for one in _accounts(provider, key).values())


def authorize(provider: Provider, profile: str = "",
              authorizing: Optional[Authorizing] = None) -> str:
    """Authorize and intentionally replace only the returned immutable account."""
    key, client_id, client_secret, fingerprint = _client(provider, profile)
    tokens, identity = (authorizing or browser_authorize)(Authorization(
        provider, client_id, client_secret, provider.base_scopes))
    _valid_identity(provider, identity)
    if not tokens.refresh:
        raise Refused(f"{provider.display_name} returned no refresh token; no account was changed")
    if not set(provider.base_scopes).issubset(tokens.scopes):
        raise Refused(f"{provider.display_name} did not grant every identity scope")
    _replace_account(provider, key, identity, tokens, fingerprint)
    return identity.email


def access(provider: Provider, capability: str, email: Optional[str], profile: str = "",
           authorizing: Optional[Authorizing] = None,
           posting: Optional[Posting] = None) -> Access:
    """Release a short-lived token, extending one account without stale overwrites."""
    scope = provider.capabilities.get(capability)
    if scope is None:
        raise Refused(f"{provider.provider} declares no OAuth capability {capability!r}")
    key, client_id, client_secret, fingerprint = _client(provider, profile)
    account = _selected(provider, email, key)
    _same_client(provider, account, fingerprint, profile)
    wanted = tuple(dict.fromkeys((*tuple(account.get("scopes") or ()), scope)))
    if scope not in account.get("scopes", ()):
        tokens, identity = (authorizing or browser_authorize)(Authorization(
            provider, client_id, client_secret, wanted))
        _valid_identity(provider, identity)
        if identity.subject != account["subject"] \
                or identity.email.casefold() != str(account["email"]).casefold():
            raise Refused(f"{provider.display_name} returned a different account; no grant changed")
        if not tokens.refresh or not set(wanted).issubset(tokens.scopes):
            raise Refused(f"{provider.display_name} did not return the requested reusable grant")
        account = _replace_account(provider, key, identity, tokens, fingerprint, expected=account)
    spent = str(account["refresh_token"])
    fields = {"client_id": client_id, "refresh_token": spent, "grant_type": "refresh_token"}
    if provider.client_secret and client_secret:
        fields["client_secret"] = client_secret
    try:
        response = (posting or post_json)(provider.token_endpoint, fields)
    except Revoked as trouble:
        raise Revoked(f"{provider.display_name} no longer accepts this account's stored "
                      f"authorization; connect it again with: {reconnect(provider, profile)}"
                      ) from trouble
    token, expires = response.get("access_token"), _seconds(response.get("expires_in"))
    if not isinstance(token, str) or not token or expires is None:
        raise Refused(f"{provider.display_name} did not return a usable access token")
    _rotated(provider, key, str(account["subject"]), spent, response.get("refresh_token"))
    return Access(token, str(account["email"]), str(account["subject"]),
                  int(time.time()) + expires)


def reconnect(provider: Provider, profile: str = "") -> str:
    """Exactly what somebody types to connect this provider and app profile again.

    Built in one place because it reaches people through refusals from three modules, and a
    recovery instruction that is nearly the command is worse than none.
    """
    return f"rundesk login {provider.provider}" + (f" --profile {profile}" if profile else "")


def browser_authorize(request: Authorization, posting: Optional[Posting] = None,
                      getting: Optional[Getting] = None) -> Tuple[Tokens, Identity]:
    """Run a loopback Desktop PKCE flow, then verify identity through the declared endpoint."""
    verifier = _url_random(64)
    challenge = _url_b64(hashlib.sha256(verifier.encode("ascii")).digest())
    state, callback_path = _url_random(32), "/" + _url_random(24)
    server = _callback_server(callback_path, state)
    redirect = f"http://127.0.0.1:{server.server_port}{callback_path}"
    query = {
        "client_id": request.client_id, "redirect_uri": redirect, "response_type": "code",
        "scope": " ".join(request.scopes), "state": state, "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    query.update(request.provider.authorization_parameters)
    url = f"{request.provider.authorization_endpoint}?{urllib.parse.urlencode(query)}"
    if not webbrowser.open(url, new=1, autoraise=True):
        print("Open this address in a browser to continue:")
        print(url)
    try:
        result = _served(server)
    finally:
        server.server_close()
    if result is None:
        raise Refused("OAuth login timed out; no account was changed")
    if result.get("error"):
        raise Refused("OAuth login was declined; no account was changed")
    code = result.get("code")
    if not code:
        raise Refused("the provider returned no authorization code")
    fields = {
        "client_id": request.client_id, "code": code, "code_verifier": verifier,
        "redirect_uri": redirect, "grant_type": "authorization_code",
    }
    if request.provider.client_secret and request.client_secret:
        fields["client_secret"] = request.client_secret
    tokens = _tokens(request.provider, (posting or post_json)(request.provider.token_endpoint,
                                                               fields))
    who = (getting or get_json)(request.provider.identity_endpoint, tokens.access)
    identity = Identity(str(who.get(request.provider.subject_field) or ""),
                        str(who.get(request.provider.email_field) or ""))
    if who.get(request.provider.verified_field) is not True:
        raise Refused(f"{request.provider.display_name} did not verify this account's email")
    _valid_identity(request.provider, identity)
    return tokens, identity


def post_json(url: str, fields: Mapping[str, str]) -> Mapping[str, object]:
    request = urllib.request.Request(url, urllib.parse.urlencode(fields).encode("ascii"),
                                     method="POST")
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    return _opened(request)


def get_json(url: str, token: str) -> Mapping[str, object]:
    request = urllib.request.Request(url, method="GET")
    request.add_header("Authorization", f"Bearer {token}")
    return _opened(request)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        raise Refused("an OAuth credential request unexpectedly redirected")


def _opened(request: urllib.request.Request) -> Mapping[str, object]:
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=30) as response:
            raw = response.read(MAX_FRAME + 1)
    except Refused:
        raise
    except urllib.error.HTTPError as trouble:
        raise _refusal(trouble) from trouble
    except (OSError, urllib.error.URLError) as trouble:
        raise Refused("the OAuth credential request could not be completed") from trouble
    if len(raw) > MAX_FRAME:
        raise Refused("the OAuth endpoint returned an oversized response")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as trouble:
        raise Refused("the OAuth endpoint returned malformed JSON") from trouble
    if not isinstance(value, dict):
        raise Refused("the OAuth endpoint returned malformed JSON")
    return value


def _refusal(trouble: urllib.error.HTTPError) -> Refused:
    """The endpoint answered and said no. Which no it said decides what a person should do next.

    An `invalid_grant` is the stored refresh token being gone, and no amount of retrying brings it
    back; anything else — a rate limit, a 500, a temporarily unreachable endpoint — is worth trying
    again with the grant already held. Collapsing the two into one message is what sends somebody
    to reconnect an account that was never the problem.
    """
    try:
        body = trouble.read(MAX_FRAME + 1)
    except (OSError, ValueError):
        body = b""
    code = ""
    try:
        said = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        said = None
    if isinstance(said, dict) and isinstance(said.get("error"), str):
        code = said["error"].strip()
    if not _ERROR_CODE.fullmatch(code):
        code = ""
    if code in _GONE:
        return Revoked(f"the stored authorization is no longer accepted ({code})")
    if code:
        return Refused(f"the OAuth endpoint refused the credential request ({code})")
    return Refused("the OAuth endpoint refused the credential request "
                   f"(HTTP {int(trouble.code)})")


def write_frame(fd: int, payload: Mapping[str, object], timeout: float = WRITE_SECONDS) -> None:
    _validated_socket(fd)
    body = json.dumps({"version": PROTOCOL, **payload}, separators=(",", ":")).encode("utf-8")
    if len(body) > MAX_FRAME:
        raise Refused("the OAuth protocol response is too large")
    frame, deadline, blocking = struct.pack(">I", len(body)) + body, time.monotonic() + timeout, \
        os.get_blocking(fd)
    written = 0
    try:
        os.set_blocking(fd, False)
        while written < len(frame):
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([], [fd], [], remaining)[1]:
                raise Refused("the response socket did not accept the answer before its deadline")
            try:
                sent = os.write(fd, frame[written:])
            except BlockingIOError:
                continue
            if sent <= 0:
                raise Refused("the response socket closed before the answer was written")
            written += sent
    finally:
        # The peer may have gone in the meantime, and a failure restoring a flag on a descriptor
        # that is already closed must not replace the refusal that says what actually happened.
        with contextlib.suppress(OSError):
            os.set_blocking(fd, blocking)


def read_frame(fd: int, timeout: float = READ_SECONDS) -> Mapping[str, object]:
    """One bounded frame, refusing rather than waiting for ever on a peer that stopped writing.

    **The deadline covers the whole frame**, not each read: a sender that delivers one byte per
    second cannot hold this open by staying technically alive. The child end of the pair belongs to
    whoever spawned this process and must be closed there once it has been inherited — while both
    ends are held open, an absent write is indistinguishable from a slow one and only this deadline
    ends the wait.
    """
    _validated_socket(fd)
    deadline = time.monotonic() + timeout
    size = struct.unpack(">I", _read_exact(fd, 4, deadline))[0]
    if size > MAX_FRAME:
        raise Refused("the OAuth protocol frame is too large")
    try:
        payload = json.loads(_read_exact(fd, size, deadline).decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as trouble:
        raise Refused("the OAuth protocol frame is malformed") from trouble
    if not isinstance(payload, dict) or payload.get("version") != PROTOCOL:
        raise Refused("the OAuth protocol version is not supported")
    return payload


def profile_key(profile: str) -> str:
    if not profile:
        return "default"
    named = profile.strip().upper()
    if secrets.name_trouble(named) or secrets.PROFILED_BY in named:
        raise Refused(f"{profile!r} is not a valid OAuth app profile name")
    return named


def _client(provider: Provider, profile: str) -> Tuple[str, str, Optional[str], str]:
    key = profile_key(profile)
    app = _application(provider, key)
    if not app or not app.get("client_id") or (provider.client_secret and not app.get("client_secret")):
        raise Refused(f"no OAuth app client is configured for {provider.display_name} profile "
                      f"{key.lower()}")
    return key, str(app["client_id"]), (str(app["client_secret"])
                                        if app.get("client_secret") else None), \
        _fingerprint(app["client_id"])


def _fingerprint(client_id: object) -> str:
    """One client, named without ever writing it down beside the grants it issued."""
    return hashlib.sha256(str(client_id or "").encode("utf-8")).hexdigest()


def _under(held: object, name: str) -> Dict[str, object]:
    """One nested mapping out of sealed state, or an empty one.

    Every reach into this document goes through here. The state is a file, and a file can be
    truncated, half-written, restored from a backup of another shape, or edited by hand — so
    `dict(held.get(name) or {})` on something that turned out to be a list raises a `ValueError`
    out of the middle of a transaction, and what a person then sees is a traceback rather than a
    refusal. Malformed state is refused as malformed state, in one place.
    """
    value = held.get(name) if isinstance(held, dict) else None
    return dict(value) if isinstance(value, dict) else {}


def _application(provider: Provider, key: str) -> Optional[Dict[str, object]]:
    app = _under(_under(_under(_document(), "providers"), provider.provider), "applications").get(
        key)
    if not isinstance(app, dict):
        return None
    if app.get("descriptor_fingerprint") != provider.fingerprint:
        raise Refused(f"the installed declaration for {provider.display_name} changed; "
                      "review it and reconnect this app profile")
    return app


def _accounts(provider: Provider, key: str) -> Dict[str, Dict[str, object]]:
    return {subject: account
            for subject, account in _under(_application(provider, key), "accounts").items()
            if isinstance(account, dict)}


def _selected(provider: Provider, email: Optional[str], key: str) -> Dict[str, object]:
    accounts = list(_accounts(provider, key).values())
    if email:
        accounts = [one for one in accounts
                    if str(one.get("email", "")).casefold() == email.casefold()]
    if not accounts:
        raise Refused(f"no matching {provider.display_name} account is connected")
    if len(accounts) != 1:
        available = ", ".join(sorted(str(one.get("email")) for one in accounts))
        raise Refused(f"more than one account is connected; choose --email from: {available}")
    return accounts[0]


def _same_client(provider: Provider, account: Mapping[str, object], fingerprint: str,
                 profile: str) -> None:
    """Refuse to spend a grant that belongs to a client this app profile no longer holds.

    A refresh token is issued to one client and is worth nothing to another, so a stored grant
    whose fingerprint no longer matches is not a token to be tried — it is an account that has to
    be connected again, and saying so is more use than whatever the endpoint would answer.
    """
    held = account.get("client_fingerprint")
    if held is not None and not hmac.compare_digest(str(held), fingerprint):
        raise Refused(f"this {provider.display_name} account was connected with a different OAuth "
                      f"app client; connect it again with: {reconnect(provider, profile)}")


def _rotated(provider: Provider, key: str, subject: str, spent: str, offered: object) -> None:
    """Keep a refresh token the provider rotated, and only over the exact one that was spent.

    A provider that returns a new refresh token has invalidated the old one, so throwing the new
    one away breaks the account at the next request rather than at this one — the worst shape a
    defect takes, because nothing fails where the cause is. Matched on the token that was actually
    used rather than on the whole account, so a login or a scope extension that landed while this
    request was in flight keeps its newer grant instead of being rolled back to this one.
    """
    if not isinstance(offered, str) or not offered or offered == spent:
        return

    def rotating(raw: Optional[str]) -> str:
        held = _document_from(raw)
        providers = dict(held["providers"])
        theirs = _under(providers, provider.provider)
        applications = _under(theirs, "applications")
        app = _under(applications, key)
        accounts = _under(app, "accounts")
        account = _under(accounts, subject)
        if account.get("refresh_token") == spent:
            account["refresh_token"] = offered
            accounts[subject], app["accounts"] = account, accounts
            applications[key], theirs["applications"] = app, applications
            providers[provider.provider] = theirs
        return _encoded({"version": VERSION, "providers": providers})

    secrets.changed(STATE, rotating)


def _replace_account(provider: Provider, key: str, identity: Identity, tokens: Tokens,
                     fingerprint: str, expected: Optional[Mapping[str, object]] = None
                     ) -> Dict[str, object]:
    account: Dict[str, object] = {
        "subject": identity.subject, "email": identity.email,
        "refresh_token": tokens.refresh, "scopes": sorted(set(tokens.scopes)),
        "client_fingerprint": fingerprint,
    }

    def replacing(raw: Optional[str]) -> str:
        held = _document_from(raw)
        providers = dict(held["providers"])
        theirs = _under(providers, provider.provider)
        applications = _under(theirs, "applications")
        app = _under(applications, key)
        if app.get("descriptor_fingerprint") != provider.fingerprint:
            raise Refused("the OAuth provider declaration changed while authorization was open")
        # **The client is checked here and not only where it was read.** Consent takes as long as a
        # person takes, and `--replace-client` in another terminal lands in the middle of it. The
        # grant now in hand was issued to the client that was configured when the browser opened;
        # writing it into an app profile holding a different client stores a refresh token under a
        # client it does not belong to, and nothing fails until the next request.
        if not hmac.compare_digest(_fingerprint(app.get("client_id")), fingerprint):
            raise Refused("the OAuth app client changed while authorization was open; the grant "
                          "belongs to the client it was issued to and was not written")
        accounts = _under(app, "accounts")
        if expected is not None and accounts.get(identity.subject) != expected:
            raise Refused("this account grant changed while consent was open; retry the integration "
                          "request so no newer grant is overwritten")
        accounts[identity.subject] = account
        app["accounts"], applications[key] = accounts, app
        theirs["applications"], providers[provider.provider] = applications, theirs
        return _encoded({"version": VERSION, "providers": providers})

    secrets.changed(STATE, replacing)
    return account


def _document() -> Dict[str, object]:
    kept = secrets.kept().get(STATE)
    if kept and kept.trouble:
        raise Refused("the sealed OAuth state cannot be read")
    return _document_from(kept.value if kept else None)


def _document_from(raw: Optional[str]) -> Dict[str, object]:
    if raw is None:
        return {"version": VERSION, "providers": {}}
    try:
        held = json.loads(raw)
    except (TypeError, ValueError) as trouble:
        raise Refused("the sealed OAuth state cannot be read") from trouble
    if not isinstance(held, dict) or held.get("version") != VERSION \
            or not isinstance(held.get("providers"), dict):
        raise Refused("the sealed OAuth state uses an unsupported version")
    return held


def _seconds(value: object) -> Optional[int]:
    """`expires_in` as a positive bounded whole number of seconds, or `None` when it is not one.

    **`True` is an `int` in Python**, and `isinstance(expires, int) and expires > 0` is exactly the
    check that turns a provider's `"expires_in": true` into a token this install believes lives for
    one second. It is rejected first and on purpose. An integral string is accepted because the
    supported provider contract permits one, and it is matched against `_DIGITS` rather than passed
    to `int()`, so `" +3600 "`, `"3.6e3"` and a unicode digit are all still refused.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if not isinstance(value, int) or value <= 0 or value > MAX_SECONDS:
        return None
    return value


def _tokens(provider: Provider, raw: Mapping[str, object]) -> Tokens:
    access, refresh, scope = raw.get("access_token"), raw.get("refresh_token"), raw.get("scope")
    expires = _seconds(raw.get("expires_in"))
    if not isinstance(access, str) or not access or expires is None:
        raise Refused(f"{provider.display_name} returned a malformed token response")
    if refresh is not None and (not isinstance(refresh, str) or not refresh):
        raise Refused(f"{provider.display_name} returned a malformed refresh token")
    return Tokens(access, refresh, expires, tuple(scope.split()) if isinstance(scope, str) else ())


def _valid_identity(provider: Provider, identity: Identity) -> None:
    if not identity.subject or not identity.email or "@" not in identity.email:
        raise Refused(f"{provider.display_name} returned no usable verified identity")


def _encoded(value: Mapping[str, object]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _callback_server(path: str, state: str):
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            try:
                query = urllib.parse.parse_qs(parsed.query, strict_parsing=True)
            except ValueError:
                query = {}
            flat = {key: values[0] for key, values in query.items() if len(values) == 1}
            allowed = ({"state", "code"} if "code" in flat
                       else {"state", "error", "error_description"})
            valid = (parsed.path == path and not parsed.fragment and set(query).issubset(allowed)
                     and len(flat) == len(query)
                     and hmac.compare_digest(flat.get("state", ""), state))
            if not valid:
                # **Answered and forgotten, never recorded.** A loopback port is reachable by
                # everything on this machine, so a browser prefetch, a `/favicon.ico`, a scanner,
                # or a request carrying somebody else's `state` all arrive here. Letting one of
                # them set a result would end a login the person is still completing — as
                # "declined", which is a lie, or as a timeout that never happened.
                self._answered(400, "Authorization rejected", "This callback was not accepted. "
                               "Return to Rundesk and try again.")
                return
            self.server.result = flat  # type: ignore[attr-defined]
            self._answered(200, "Authorization received",
                           "Return to Rundesk while it verifies the account. This tab will try to "
                           "close in <span id=count>3</span> seconds; if the browser blocks it, "
                           "you may close this tab manually.",
                           "<script>let n=3;setInterval(()=>{n-=1;document.getElementById("
                           "'count').textContent=n;if(n<=0)window.close()},1000)</script>")

        def do_HEAD(self) -> None:
            self._not_this()

        def do_POST(self) -> None:
            self._not_this()

        def _not_this(self) -> None:
            """A callback is a GET. Anything else is answered and never ends the wait either."""
            self._answered(405, "Not accepted", "This address only answers the browser callback "
                           "of a sign-in that is already under way.")

        def _answered(self, status: int, title: str, said: str, script: str = "") -> None:
            body = (f"<!doctype html><meta charset=utf-8><title>{title}</title>"
                    f"<h1>{title}</h1><p>{said}</p>{script}")
            self.send_response(status)
            for name, value in (("Content-Type", "text/html; charset=utf-8"),
                                ("Cache-Control", "no-store"), ("Pragma", "no-cache"),
                                ("Referrer-Policy", "no-referrer"),
                                ("X-Content-Type-Options", "nosniff"),
                                ("Content-Security-Policy",
                                 "default-src 'none'; script-src 'unsafe-inline'")):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    server.result = None
    return server


def _served(server) -> Optional[Mapping[str, str]]:
    """Keep answering until the one authenticated callback arrives, or the whole wait is spent.

    Serving exactly one request was the defect: whichever request reached the port first decided
    the login, and on a machine where something else speaks to loopback that is not the browser's.
    The deadline is the *whole* wait rather than a per-request one, so a stream of stray requests
    cannot extend it either.
    """
    deadline = time.monotonic() + CALLBACK_SECONDS
    while server.result is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        server.timeout = remaining
        server.handle_request()
    return server.result


def _url_random(size: int) -> str:
    return _url_b64(randomness.token_bytes(size))


def _url_b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _read_exact(fd: int, wanted: int, deadline: float) -> bytes:
    held = bytearray()
    while len(held) < wanted:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise Refused("the OAuth protocol frame did not arrive before its deadline")
        try:
            part = os.read(fd, wanted - len(held))
        except BlockingIOError:
            continue
        except OSError as trouble:
            raise Refused("the OAuth protocol frame could not be read") from trouble
        if not part:
            raise Refused("the OAuth protocol frame ended early")
        held.extend(part)
    return bytes(held)


def _validated_socket(fd: int) -> None:
    if fd in (0, 1, 2) or fd < 0:
        raise Refused("the response FD may not be stdin, stdout, or stderr")
    try:
        kind, copy = os.fstat(fd).st_mode, os.dup(fd)
    except OSError as trouble:
        raise Refused("the response FD is not an open socket") from trouble
    try:
        held = socket.socket(fileno=copy)
    except OSError as trouble:
        os.close(copy)
        raise Refused("the response FD is not an open socket") from trouble
    try:
        if not stat.S_ISSOCK(kind) or held.family != socket.AF_UNIX \
                or held.getsockname() not in ("", b"") or held.getpeername() not in ("", b""):
            raise Refused("the response FD must be a connected anonymous local socket")
    except OSError as trouble:
        raise Refused("the response FD must be a connected anonymous local socket") from trouble
    finally:
        held.close()
