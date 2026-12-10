"""Declarative OAuth provider discovery from installed catalog skills.

A declaration is **data and never code**: nothing here imports, executes, or evaluates anything a
catalog ships. Everything is bounded before it is believed, because these files arrive from a
catalog an owner installed rather than from this repository.
"""

import hashlib
import json
from pathlib import Path
from typing import Dict, List, Mapping, NamedTuple, Optional, Tuple
from urllib.parse import urlsplit

from rundesk.core import oauth as mechanics
from rundesk.skills import library

DECLARED = "oauth-provider.json"
SCHEMA = 1
FIELDS = {"schema", "provider", "display_name", "authorization_endpoint", "token_endpoint",
          "identity_endpoint", "base_scopes", "identity", "authorization_parameters",
          "client_secret", "capabilities"}

#: What a declaration may weigh, what a value in one may be, and how many of each there may be.
#:
#: **Bounds before belief.** The whole file is parsed into memory, every string in it is hashed
#: into a fingerprint, and some of them are printed in a refusal a person reads. A declaration with
#: a million capabilities or a megabyte display name is not a provider, and refusing it by size is
#: cheaper and more honest than discovering its shape one field at a time.
MAX_BYTES = 65536
MAX_TEXT = 1024
MAX_ITEMS = 64

#: How many unreadable declarations are named at once when a lookup fails. Enough to act on, and
#: not a whole broken catalog pasted into one line.
MAX_NAMED = 5


class Refused(Exception):
    """A catalog OAuth declaration that cannot safely be used."""


class Found(NamedTuple):
    """What is installed: the providers usable now, and the ones that are not, with why.

    Two answers rather than one because they are used differently. `providers` is what a person may
    be offered; `ambiguous` is a provider ID this install refuses to resolve at all, and asking for
    one of those by name has to say why rather than "no such provider".
    """

    providers: Tuple[mechanics.Provider, ...]
    ambiguous: Mapping[str, str]
    unreadable: Tuple[str, ...]


def read(at: Path) -> mechanics.Provider:
    declared = at / DECLARED
    try:
        if declared.stat().st_size > MAX_BYTES:
            raise Refused(f"{declared} is larger than an OAuth provider declaration may be")
        value = json.loads(declared.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError) as trouble:
        raise Refused(f"{declared} is not readable JSON") from trouble
    if not isinstance(value, dict) or set(value) != FIELDS or value.get("schema") != SCHEMA:
        raise Refused(f"{declared} does not use OAuth provider schema {SCHEMA}")
    provider = _identifier(value.get("provider"), "provider", declared)
    display = _text(value.get("display_name"), "display_name", declared)
    endpoints = [_endpoint(value.get(name), name, declared) for name in
                 ("authorization_endpoint", "token_endpoint", "identity_endpoint")]
    scopes = _strings(value.get("base_scopes"), "base_scopes", declared)
    identity = value.get("identity")
    if not isinstance(identity, dict) or set(identity) != {"subject", "email", "email_verified"}:
        raise Refused(f"{declared} identity must name subject, email, and email_verified fields")
    fields = [_text(identity.get(name), f"identity.{name}", declared)
              for name in ("subject", "email", "email_verified")]
    parameters = _mapping(value.get("authorization_parameters"), declared)
    overlap = set(parameters) & mechanics.RESERVED_AUTH
    if overlap:
        raise Refused(f"{declared} may not override OAuth mechanics: {', '.join(sorted(overlap))}")
    secret = value.get("client_secret")
    if not isinstance(secret, bool):
        raise Refused(f"{declared} client_secret must be true or false")
    capabilities = _mapping(value.get("capabilities"), declared, identifiers=True)
    if not capabilities:
        raise Refused(f"{declared} must declare at least one capability")
    return mechanics.Provider(provider, display, *endpoints, tuple(scopes), *fields, parameters,
                              secret, capabilities,
                              _fingerprint(provider, endpoints, scopes, fields, parameters, secret,
                                           capabilities))


def _fingerprint(provider: str, endpoints: List[str], scopes: List[str], fields: List[str],
                 parameters: Mapping[str, str], secret: bool,
                 capabilities: Mapping[str, str]) -> str:
    """What "the declaration changed" means, and deliberately not the whole file.

    **`display_name` is excluded and everything else is included.** A fingerprint over the raw
    bytes made a typo fix in a provider's display name indistinguishable from its token endpoint
    being swapped, and both then cost every owner on that catalog a reconnection of every account —
    which teaches people that drift refusals are noise, which is the failure that matters.

    The rule this leaves is the strong one, and it is worth stating plainly: **every other field is
    behaviour.** Adding a capability, reordering base scopes, or changing an authorization
    parameter all count as drift and are refused until reviewed, even where the existing grants
    would still have worked. A declaration is where a catalog says which endpoints hold an owner's
    credentials; the cost of re-consenting is smaller than the cost of not noticing.

    Built from the validated values rather than from the file, so whitespace and key order in the
    JSON do not decide whether an install thinks its provider moved.
    """
    semantic = {
        "schema": SCHEMA, "provider": provider,
        "authorization_endpoint": endpoints[0], "token_endpoint": endpoints[1],
        "identity_endpoint": endpoints[2], "base_scopes": list(scopes),
        "identity": {"subject": fields[0], "email": fields[1], "email_verified": fields[2]},
        "authorization_parameters": dict(parameters), "client_secret": secret,
        "capabilities": dict(capabilities),
    }
    return hashlib.sha256(
        json.dumps(semantic, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def found() -> Found:
    """Every installed declaration, sorted into what can be used and what cannot.

    **One broken declaration does not deny every provider**, and that boundary is chosen rather
    than inherited. Installation already refuses a catalog holding an unreadable declaration, so a
    bad one reaches this point only by being edited in place afterwards — and at that moment the
    owner is most likely reaching for a *different* provider to get some work done. Raising here
    would take the whole login surface away over a file nobody asked about.

    Two things are still refused outright, because both make an answer untrustworthy rather than
    merely absent. A provider ID declared by two skills is ambiguous: choosing either one silently
    picks whose endpoints an owner's credentials go to. And the declaration actually asked for is
    refused with its own reason, never reported as "no such provider" — those are opposite remedies.
    """
    providers: Dict[str, mechanics.Provider] = {}
    owners: Dict[str, str] = {}
    ambiguous: Dict[str, str] = {}
    unreadable: List[str] = []
    for skill in library.every():
        if not skill.at.joinpath(DECLARED).is_file():
            continue
        try:
            provider = read(skill.at)
        except Refused as trouble:
            unreadable.append(f"{skill.address}: {trouble}")
            continue
        name = provider.provider
        if name in ambiguous:
            continue
        if name in providers:
            ambiguous[name] = (f"OAuth provider {name!r} is declared by both {owners[name]} and "
                               f"{skill.address}; remove one of them")
            del providers[name]
            continue
        providers[name], owners[name] = provider, skill.address
    return Found(tuple(providers[name] for name in sorted(providers)), ambiguous,
                 tuple(sorted(unreadable)))


def every() -> List[mechanics.Provider]:
    """Every provider that can be used right now, in the order a person reads a list."""
    return list(found().providers)


def named(name: str) -> mechanics.Provider:
    installed = found()
    for provider in installed.providers:
        if provider.provider == name:
            return provider
    if name in installed.ambiguous:
        raise Refused(installed.ambiguous[name])
    available = ", ".join(one.provider for one in installed.providers) or "none"
    said = f"there is no installed OAuth provider called {name!r} (available: {available})"
    if installed.unreadable:
        shown = list(installed.unreadable[:MAX_NAMED])
        rest = len(installed.unreadable) - len(shown)
        said += ("; declarations that could not be read: " + "; ".join(shown)
                 + (f"; and {rest} more" if rest else ""))
    raise Refused(said)


def trouble_with(at: Path) -> Optional[str]:
    """Why an installed skill's declaration cannot be used, for the gate before it is installed.

    Strict where `found` is forgiving, and on purpose: this is the moment a catalog is accepted, so
    a declaration that cannot be read is refused before it is anywhere an owner has to notice it.
    """
    if not at.joinpath(DECLARED).exists():
        return None
    try:
        read(at)
    except Refused as trouble:
        return str(trouble)
    return None


def _text(value: object, field: str, at: Path) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_TEXT:
        raise Refused(f"{at} {field} must be a non-empty bounded string")
    return value.strip()


def _identifier(value: object, field: str, at: Path) -> str:
    text = _text(value, field, at)
    if len(text) > library.NAMED_LIMIT or not library.CALLED.fullmatch(text):
        raise Refused(f"{at} {field} must be a lowercase hyphenated identifier")
    return text


def _endpoint(value: object, field: str, at: Path) -> str:
    """One HTTPS endpoint, and nothing this module would then have to guess how to join to.

    **A query is refused as well as a fragment.** The authorization endpoint has Rundesk's own
    parameters appended to it with a `?`, so one that already carried a query produced a second
    `?` and an address no provider would accept — and the token and identity endpoints are refused
    the same way rather than being the two that are allowed to differ from it.
    """
    endpoint = _text(value, field, at)
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password \
            or parsed.query or parsed.fragment:
        raise Refused(f"{at} {field} must be an HTTPS URL without credentials, a query, or a "
                      "fragment")
    return endpoint


def _strings(value: object, field: str, at: Path) -> List[str]:
    if not isinstance(value, list) or not value or len(value) > MAX_ITEMS \
            or any(not isinstance(one, str) or not one.strip() or len(one) > MAX_TEXT
                   for one in value):
        raise Refused(f"{at} {field} must be a bounded list of non-empty strings")
    result = [one.strip() for one in value]
    if len(result) != len(set(result)):
        raise Refused(f"{at} {field} contains duplicates")
    return result


def _mapping(value: object, at: Path, identifiers: bool = False) -> Mapping[str, str]:
    if not isinstance(value, dict) or len(value) > MAX_ITEMS:
        raise Refused(f"{at} expected a bounded string mapping")
    answer: Dict[str, str] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, str) or not item.strip() \
                or len(item) > MAX_TEXT:
            raise Refused(f"{at} expected a bounded string mapping")
        name = _identifier(key, "capability", at) if identifiers else _text(key, "mapping key", at)
        answer[name] = item.strip()
    return answer
