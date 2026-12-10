# Skills that reach external services

Read this before adding credentials, profiles, or a script that calls an API or service. A skill that
only teaches a workflow needs none of this.

## Declare required values

Put `rundesk.json` beside `SKILL.md`. Its only key is `needs`, mapping each environment variable to an
actionable explanation:

```json
{
  "needs": {
    "JIRA_BASE_URL": "your Jira site, e.g. https://acme.atlassian.net",
    "JIRA_EMAIL": "the account the token belongs to",
    "JIRA_API_TOKEN": "an API token from id.atlassian.com"
  }
}
```

- Declare only required values. Omit `rundesk.json` when nothing is required.
- Use plain names. Rundesk derives named profiles from suffixed values such as
  `JIRA_API_TOKEN__ACME`.
- Order values as an owner should enter them: service, account, then credential.
- Explain where to obtain each value. `doctor` repeats this text when the value is missing.
- Never put a token or credential in the skill.

An owner configures the declared values at their own terminal:

```sh
"$RUNDESK_COMMAND" skills configure <catalog>/<skill>
"$RUNDESK_COMMAND" skills configure <catalog>/<skill> --profile <name>
```

New values reach the next turn, not the current one; a running process cannot receive a changed
environment.

## Declare an OAuth provider

When a catalog supplies an OAuth-backed integration, put `oauth-provider.json` beside the owning
`SKILL.md`. It is declarative data, never executable code. Schema 1 has exactly these fields:

```json
{
  "schema": 1,
  "provider": "example",
  "display_name": "Example",
  "authorization_endpoint": "https://identity.example/authorize",
  "token_endpoint": "https://identity.example/token",
  "identity_endpoint": "https://identity.example/me",
  "base_scopes": ["identity"],
  "identity": {"subject": "subject", "email": "email", "email_verified": "verified"},
  "authorization_parameters": {"prompt": "consent"},
  "client_secret": true,
  "capabilities": {"read-reports": "reports.read"}
}
```

Provider and capability IDs are lowercase hyphenated names. Endpoints must be HTTPS with no embedded
credentials, **no query string, and no fragment** — Rundesk appends its own authorization parameters
with a `?`, so an endpoint carrying a query is ambiguous and is refused rather than guessed at. Base
scopes establish a verified immutable subject and email; each capability maps to exactly the
additional scope its integration needs. Authorization parameters may add provider-required string
values but cannot override Rundesk's client, redirect, response, scope, state, or PKCE fields.

Everything is bounded: the file itself, each string in it, and how many scopes, parameters and
capabilities it may declare. Duplicate provider IDs, malformed definitions, insecure endpoints,
unknown capabilities, and redirects from credential endpoints are refused. A catalog holding a
declaration that cannot be read is refused at install and update. After installation, one broken
declaration no longer denies every other provider: it is reported by name when a lookup fails, while
providers that still read correctly keep working. A provider ID declared by two installed skills is
ambiguous and is refused for that ID alone.

**Descriptor drift.** Rundesk fingerprints every declared field except `display_name`, and refuses
an app profile whose declaration has moved until an owner reviews it and reconnects. Renaming a
provider for readability is therefore free; changing an endpoint, an identity field, a base scope,
an authorization parameter, the `client_secret` flag, or **any** capability mapping — including
adding a new one — is drift and costs a reconnection. Batch capability additions accordingly.

Owners run `"$RUNDESK_COMMAND" login <provider> [--profile <app-profile>]`; Rundesk prompts for
missing app client values and seals clients and grants. `--profile` always selects an OAuth app;
integration `--email` selects a verified account. A missing capability scope reopens consent for
that same account. Provider-specific app-console instructions belong in this skill, not Rundesk.

An integration creates `socket.socketpair()`, inherits one end, and invokes one of:

```sh
"$RUNDESK_COMMAND" _oauth accounts <provider> --response-fd <fd> [--profile <app-profile>]
"$RUNDESK_COMMAND" _oauth access <provider> <capability> --response-fd <fd> [--profile <app-profile>] [--email <address>]
```

Read a four-byte big-endian length then bounded version-1 JSON. Access success contains only a
short-lived bearer token plus expiry, email, and subject. **Close your copy of the child end of the
pair as soon as it has been inherited**, or a missing answer is indistinguishable from a slow one
and only a deadline ends the wait; give the whole transaction — spawn, read, reap — one shared
deadline. Never expose the inherited FD or token in stdout, stderr, argv, environment, logs, or
skill files.

A refusal is framed on the same socket as `{"version":1,"ok":false,"error":"…"}` before the command
exits non-zero, so prefer the framed reason to whatever was printed. When Rundesk reports the stored
authorization as revoked or expired it names the exact `rundesk login` to run; pass that through
rather than rewriting it.

Contract tests must use socket pairs and injected offline authorization/token boundaries; cover
multiple accounts, unknown capability, malformed/duplicate declarations, consent identity mismatch,
concurrent scope extension, a peer that never answers, and a token response whose `expires_in` is a
boolean or an out-of-range value.

## Read values in a script

Read values from the ordinary process environment at the moment they are used. Accept a profile as
input; rundesk does not remap a named profile onto the unsuffixed names:

```python
import argparse
import os

parser = argparse.ArgumentParser()
parser.add_argument("--profile", default="")
profile = parser.parse_args().profile.strip().upper()

def env_name(name):
    return f"{name}__{profile}" if profile else name

base = os.environ[env_name("JIRA_BASE_URL")]
token = os.environ[env_name("JIRA_API_TOKEN")]
```

Never write a value into the agent's files or logs. Rundesk keeps values in its private credential
store; backups carry the sealed store and its key, so their location must be protected.

For multiple accounts, list the complete profiles and ask which one to use when the request does not
decide:

```sh
"$RUNDESK_COMMAND" skills profiles <catalog>/<skill>
```

A named profile carries all of its own suffixed values. Pass the selected name to the script's
`--profile` option. Do not fall back to an unsuffixed value; that can combine one account's URL with
another account's token.

## Ship commands deliberately

Put runnable commands directly under `scripts/`; use subdirectories only for code those commands
import. Tell the agent exactly when to run each command and which arguments it takes.

Rundesk installs no dependencies for a skill. Keep a script self-contained with its language's
standard library, or explicitly check for an external program and report how to obtain it. Make each
command executable, return non-zero on failure, send the reason to stderr, and keep successful output
bounded and token-lean.

Prefer concise plain text over JSON when an agent will read the result. Emit structured data only when
another program, rather than the model, needs it.

## Diagnose configuration

```sh
"$RUNDESK_COMMAND" skills doctor <agent>
"$RUNDESK_COMMAND" env check <NAME>
```

`doctor` names the unusable profile, missing value, or non-executable command and prints the repair.
`env check` distinguishes a missing value from one the install cannot read. Do not report the service
broken until both checks pass.
