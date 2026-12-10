# OAuth login

Use `"$RUNDESK_COMMAND" login --help` as authoritative. Provider-specific app creation, consent,
API, and scope instructions live in the installed provider skill.

```sh
"$RUNDESK_COMMAND" login <provider>
"$RUNDESK_COMMAND" login <provider> --profile work
```

A profile selects an OAuth app/client configuration, never a signed-in account. First use prompts
for the client ID and, when required, a no-echo secret; a closed or empty stdin is refused in words
rather than hanging or raising. Never pass either in argv or store it in a skill. Repeat login to
add accounts. Integrations select an account with `--email` and the app with `--profile`; a missing
declared capability scope may reopen consent for that same account.

## Replace an app client

```sh
"$RUNDESK_COMMAND" login <provider> --profile work --replace-client            # preview only
"$RUNDESK_COMMAND" login <provider> --profile work --replace-client --confirm  # do it
```

Without `--confirm` nothing is prompted for and nothing changes: the command names how many
connected grants would be discarded and refuses. With `--confirm`, the replacement client is
authorized first and only then written, so a declined or incomplete browser step leaves the old
client and its grants exactly as they were. On success only that one app profile is rewritten, and
grants issued to the old client are discarded because a different client cannot refresh them.

## Recover

Retry declined, timed-out, wrong-account, or concurrent consent failures. A changed declaration is
refused until reviewed and reconnected; every declared field except the display name counts as a
change. When a provider reports the stored authorization as revoked or expired, rundesk names the
exact login command to run and deletes nothing — any other failure is worth retrying first.

Report the command's own words. Never quote a token, a client secret, or the sealed document.

## What is sealed, and what that is worth

OAuth clients and grants live under one reserved name that `env list`, `env check`, `env set`,
`env unset`, and `skills configure` all refuse, and that is excluded from every provider turn. That
prevents routine distribution and accidental mutation. It is not a sandbox: an agent already
authorized to run code as the owner reads the sealed file and its key off disk. Backups include
that key, so a backup needs the same protection the install does.
