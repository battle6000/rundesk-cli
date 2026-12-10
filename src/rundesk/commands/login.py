"""`rundesk login` — connect an account using an installed provider declaration.

Provider-neutral throughout: which provider exists, what it is called, where it authorizes, and
what its capabilities are all come from a catalog's `oauth-provider.json`. Nothing here names one.

**Neither client value is ever typed as an argument**, for the reason `commands.env` sets out at
length: `argv` is in the shell's history the moment you press return and visible in `ps` to every
other user on the machine while the command runs. Both are read through `env.typed`, which is the
one prompt in this product that is not echoed at a terminal, reads a line when something is piping
in, and answers `None` rather than raising when stdin is closed — the case that reached a person as
an `AttributeError` traceback before it was written down once and shared.
"""

import argparse
import sys
from typing import Callable, Optional

from rundesk.commands import Subcommands, env
from rundesk.core import oauth, secrets
from rundesk.exits import FAILED, OK
from rundesk.skills import oauth as declarations

#: How a value is asked for. The seam a suite replaces, and the reason no case here needs a tty.
Asking = Callable[[str], Optional[str]]


def register(sub: Subcommands) -> None:
    login = sub.add_parser("login", help="connect an account through its verified sign-in flow")
    login.add_argument("provider", help="provider ID declared by an installed catalog skill")
    login.add_argument("--profile", default="", help="OAuth app profile (default: default)")
    login.add_argument("--replace-client", action="store_true",
                       help="replace this app client and discard its old account grants")
    login.add_argument("--confirm", action="store_true",
                       help="required with --replace-client after reviewing its impact")


def cmd_login(args: argparse.Namespace, authorizing: Optional[oauth.Authorizing] = None,
              asking: Optional[Asking] = None) -> int:
    ask = asking or env.typed
    try:
        provider = declarations.named(args.provider)
        if args.confirm and not args.replace_client:
            raise oauth.Refused("--confirm is only used with --replace-client")
        if args.replace_client and not args.confirm:
            raise oauth.Refused(_preview(provider, args.profile))
        if args.replace_client or not oauth.configured(provider, args.profile):
            client_id = _said(ask, f"{provider.display_name} OAuth client ID", "client ID")
            client_secret = (_said(ask, f"{provider.display_name} OAuth client secret",
                                   "client secret") if provider.client_secret else None)
            if args.replace_client:
                email = oauth.replace_client(provider, args.profile, client_id, client_secret,
                                             authorizing)
            else:
                oauth.configure(provider, args.profile, client_id, client_secret)
                email = oauth.authorize(provider, args.profile, authorizing=authorizing)
        else:
            email = oauth.authorize(provider, args.profile, authorizing=authorizing)
    except (oauth.Refused, declarations.Refused, secrets.Refused, secrets.Stuck,
            OSError) as trouble:
        print(f"login: FAILED — {trouble}", file=sys.stderr)
        return FAILED
    print(f"Connected {email}")
    return OK


def _preview(provider: oauth.Provider, profile: str) -> str:
    """What `--replace-client` would do, said before anything is asked for or changed."""
    name = oauth.profile_key(profile).lower()
    count = oauth.account_count(provider, profile)
    return (f"replacing the {provider.provider} app client for profile {name} will discard "
            f"{count} connected account grant(s) and cannot be undone; the replacement is "
            f"authorized first and the old client is kept if it fails. Repeat with --confirm")


def _said(ask: Asking, prompt: str, what: str) -> str:
    """One value from whoever is typing, or a refusal — never a traceback and never a hang.

    `env.typed` answers `None` for every way there is to have nothing: a closed stdin, an empty
    pipe, an end-of-file, a Ctrl-C at the prompt. All of them mean the same thing to this command,
    and it is the one thing a non-interactive caller must be told rather than shown a stack for.
    """
    said = ask(f"{prompt}: ")
    if not said or not said.strip():
        raise oauth.Refused(f"no OAuth {what} was given; nothing was changed")
    return said.strip()
