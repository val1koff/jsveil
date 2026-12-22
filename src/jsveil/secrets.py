"""Find credentials in source text, and grade them by what they actually expose."""

from __future__ import annotations

import base64
import binascii
import json
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from jsveil.jsmodel import Module
from jsveil.models import Secret
from jsveil.noise import CSS_MODULE, entropy

SEVERITIES = ["critical", "high", "medium", "low", "info"]


@dataclass(frozen=True)
class SecretRule:
    name: str
    severity: str
    pattern: re.Pattern[str]
    hints: tuple[str, ...]  # one of these must occur in the text; far cheaper to test than the pattern
    note: str = ""


def _r(name: str, severity: str, hints: str, pattern: str, note: str = "") -> SecretRule:
    return SecretRule(name, severity, re.compile(pattern), tuple(hints.split()), note)


_PUBLIC = "public by design; check its restrictions"

RULES = [
    _r("Private key", "critical", "-----BEGIN", r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY(?: BLOCK)?-----(?:\\n|\s)*[A-Za-z0-9+/=]{20,}"),
    _r("AWS access key ID", "high", "AKIA ASIA", r"\b(?:AKIA|ASIA)[A-Z2-7]{16}\b", "an identifier; the matching secret key is often nearby"),
    _r("Stripe secret key", "critical", "k_live_", r"\b[sr]k_live_[0-9a-zA-Z]{20,}\b"),
    _r("Stripe test secret key", "medium", "k_test_", r"\b[sr]k_test_[0-9a-zA-Z]{20,}\b"),
    _r("Stripe publishable key", "info", "pk_", r"\bpk_(?:live|test)_[0-9a-zA-Z]{20,}\b", _PUBLIC),
    _r("GitHub token", "critical", "ghp_ gho_ ghu_ ghs_ ghr_ github_pat_", r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{60,})\b"),
    _r("GitLab token", "critical", "glpat-", r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    _r("Slack token", "critical", "xox", r"\bxox[baprs]-[A-Za-z0-9-]{20,}\b"),
    _r("Slack webhook", "high", "hooks.slack.com", r"https://hooks\.slack\.com/services/T\w+/B\w+/\w{20,}"),
    _r("Discord webhook", "high", "/api/webhooks/", r"https://(?:ptb\.|canary\.)?discord(?:app)?\.com/api/webhooks/\d{15,}/[\w-]{50,}"),
    _r("Telegram bot token", "high", ":AA", r"\b\d{8,10}:AA[\w-]{33}\b"),
    _r("OpenAI API key", "critical", "T3BlbkFJ", r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{20,}T3BlbkFJ[A-Za-z0-9_-]{20,}"),
    _r("Anthropic API key", "critical", "sk-ant-", r"\bsk-ant-[a-z0-9]+-[A-Za-z0-9_-]{60,}"),
    _r("SendGrid API key", "critical", "SG.", r"\bSG\.[\w-]{22}\.[\w-]{43}\b"),
    _r("Twilio API key", "high", "SK", r"\bSK[0-9a-f]{32}\b"),
    _r("Mailgun API key", "high", "key-", r"\bkey-[0-9a-f]{32}\b"),
    _r("npm token", "critical", "npm_", r"\bnpm_[A-Za-z0-9]{36}\b"),
    _r("Shopify token", "critical", "shpat_ shpca_ shppa_ shpss_", r"\bshp(?:at|ca|pa|ss)_[0-9a-fA-F]{32}\b"),
    _r("Supabase secret key", "critical", "sb_secret_", r"\bsb_secret_[A-Za-z0-9_-]{20,}\b"),
    _r("Google OAuth client secret", "high", "GOCSPX-", r"\bGOCSPX-[\w-]{28}\b"),
    _r("Google API key", "low", "AIza", r"\bAIza[0-9A-Za-z_-]{35}\b", _PUBLIC),
    _r("Mapbox public token", "info", "pk.eyJ", r"\bpk\.eyJ[\w-]{20,}\.[\w-]{20,}\b", _PUBLIC),
    _r("Mapbox secret token", "high", "sk.eyJ", r"\bsk\.eyJ[\w-]{20,}\.[\w-]{20,}\b"),
    _r("Sentry DSN", "info", "@", r"https://[0-9a-f]{32}(?::[0-9a-f]{32})?@[\w.-]+/\d+", _PUBLIC),
    _r("Credentials in URL", "high", "@", r"\b(?:https?|postgres(?:ql)?|mysql|mongodb(?:\+srv)?|redis|amqps?|ftp)://[^\s:/@\"'`{}$<>]{1,64}:[^\s:/@\"'`{}$<>]{3,64}@[\w.-]+\w(?::\d+)?(?:/[\w./?=&%-]*)?"),
    _r("RPC provider key", "low", "infura.io alchemy.com alchemyapi.io ankr.com quiknode.pro", r"\bhttps?://[\w.-]*(?:infura\.io/v3|alchemy(?:api)?\.(?:com|io)/v2|ankr\.com/\w+|quiknode\.pro)/[\w-]{32,64}\b", "metered; check that the provider restricts it by origin"),
    _r("JWT", "medium", "eyJ", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
]  # fmt: skip

# Shared demo keys that ethers.js ships with: Ankr, Infura (v5 and v6) and Alchemy. Not the target's secret.
_LIBRARY_KEYS = ("9f7d929b018cdffb", "84842078b0994663", "_gg7wSSi0KMBsdKn")

_VALUE = re.compile(r"""(?<![=!<>])[:=]\s?(["'`])([^"'`\s\\]{8,256})\1""")
_KEY_BEFORE = re.compile(r"""([A-Za-z_$][\w$.-]{0,60})["'`]?\s*$""")
_BASIC = re.compile(r"""\bBasic ([A-Za-z0-9+/]{12,}={0,2})(?=["'`])""")
_SECRET_KEY = re.compile(
    r"(?:secret|passw(?:or)?d|passwd|pwd|private_?key|access_?key|api_?key|apikey|auth_?token|access_?token|"
    r"client_?secret|encryption_?key|signing_?key|bearer|credential|service_?key|admin_?key|_token$|^token$|Token$)",
    re.I,
)
_PASSWORD_KEY = re.compile(r"(passw(?:or)?d|pwd|secret)$", re.I)
_PLACEHOLDER = re.compile(
    r"example|placeholder|changeme|\b(?:your|my)[_-]|xxxx|<|\$\{|dummy|sample|\bnull\b|undefined|redacted|\*{3}|0{8}|12345678|"
    r"lorem|abcdefgh|process\.env|__\w+__",
    re.I,
)


_OPAQUE = re.compile(r"(?=[\w+/=-]*[a-z])(?=[\w+/=-]*[A-Z])(?=[\w+/=-]*\d)[\w+=-]{24,}")


def _decode(segment: str) -> dict | None:
    try:
        data = json.loads(base64.urlsafe_b64decode(segment + "=" * (-len(segment) % 4)))
    except (binascii.Error, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _grade_jwt(token: str) -> tuple[str, str] | None:
    """Read the claims: a Supabase ``anon`` token is public, ``service_role`` bypasses every policy."""
    header, claims = _decode(token.split(".")[0]), _decode(token.split(".")[1])
    if header is None or claims is None:
        return None
    facts = [f"{k}={claims[k]}" for k in ("iss", "role", "sub", "aud", "scope", "exp") if k in claims]
    note = ", ".join(facts)[:160]
    role = str(claims.get("role", "")).lower()
    if role == "anon":
        return "info", f"{note}; {_PUBLIC}"
    if role in ("service_role", "admin", "superuser", "root"):
        return "critical", f"{note}; privileged role"
    return "medium", note


def _assignments(text: str) -> Iterator[tuple[int, str, str]]:
    """(position of the value, key, value) for ``key: "value"`` and ``key = "value"``."""
    for m in _VALUE.finditer(text):
        key = _KEY_BEFORE.search(text[max(0, m.start() - 64) : m.start()])
        if key is not None:
            yield m.start(2), key.group(1), m.group(2)


def _is_worded_password(key: str, value: str) -> bool:
    """``testingPassword = "IamUsedForTesting"``. Without a digit only the name of the key gives it away,
    and labels (``password: "Contraseña"``) and component names (``ForgotPasswordView``) must stay out."""
    name = _PASSWORD_KEY.search(key)
    if name is None or re.search(r"[\d\s./(){}\[\],;<>]", value) or _PLACEHOLDER.search(value):
        return False
    humps = len(re.findall(r"[A-Z][a-z]", value)) + bool(re.match(r"[a-z]", value))
    symbol = re.search(r"[!@#$%^&*+?]", value[1:])
    return humps >= 2 and (bool(symbol) or name.group(1)[:4].lower() not in value.lower())


def _is_generic_secret(key: str, value: str) -> bool:
    if not _SECRET_KEY.search(key) or _PLACEHOLDER.search(value) or CSS_MODULE.search(value):
        return False
    if re.search(r"\s|^[./#@]|://|[(){}\[\],;]", value) or re.fullmatch(r"[a-z]+(?:[-_.:/ ][a-z]+)*", value, re.I):
        return False  # selectors, routes, translation keys, words
    if re.fullmatch(r"[a-zA-Z]+(?:[A-Z][a-z]+)+", value) or value.lower() in key.lower():
        return False  # camelCase identifiers
    if len(set(value)) < 6:
        return False
    classes = sum(bool(re.search(c, value)) for c in (r"[a-z]", r"[A-Z]", r"\d", r"[^\w]"))
    strong_name = re.search(r"passw|secret|pwd", key, re.I)
    return entropy(value) >= (2.8 if strong_name else 3.3) and classes >= 2 and bool(re.search(r"\d", value))


def _basic_auth(encoded: str) -> str | None:
    try:
        decoded = base64.b64decode(encoded, validate=True).decode("ascii")
    except (binascii.Error, ValueError):
        return None
    return decoded if re.fullmatch(r"[^\s:]+:[^\s]+", decoded) else None


def scan(module: Module) -> list[Secret]:
    text = module.src.decode("utf-8", "replace")
    if len(text) == len(module.src):
        offset: Callable[[int], int] = lambda i: i  # noqa: E731
    else:
        offset = lambda i: len(text[:i].encode("utf-8", "replace"))  # noqa: E731

    found: dict[str, Secret] = {}

    def add(rule: str, severity: str, value: str, start: int, key: str = "", note: str = "") -> None:
        if value not in found and not any(k in value for k in _LIBRARY_KEYS):
            found[value] = Secret(rule, severity, value, module.location_at(offset(start)), key, note)

    for rule in RULES:
        if not any(h in text for h in rule.hints):
            continue
        for m in rule.pattern.finditer(text):
            value = m.group(0)
            severity, note = rule.severity, rule.note
            if rule.name == "JWT":
                graded = _grade_jwt(value)
                if graded is None:
                    continue
                severity, note = graded
            elif _PLACEHOLDER.search(value) or (len(value) > 16 and len(set(value)) < 8):
                continue
            if rule.name == "Credentials in URL" and re.search(r"//(?:user(?:name)?|foo|usr|u):", value, re.I):
                continue
            add(rule.name, severity, value, m.start(), note=note)
    for m in _BASIC.finditer(text):
        if (decoded := _basic_auth(m.group(1))) is not None:
            add("Basic auth header", "high", m.group(1), m.start(), note=f"user {decoded.split(':')[0]}")
    known = " ".join(found)
    for start, key, value in _assignments(text):
        if value not in known and _is_generic_secret(key, value):
            severity = "medium" if re.search(r"passw|secret|private|pwd", key, re.I) else "low"
            add("Hard-coded credential", severity, value, start, key, "matched by name and entropy")
        elif value not in known and _is_worded_password(key, value):
            add("Hard-coded credential", "low", value, start, key, "matched by name only")
    return list(found.values())


def scan_all(modules: list[Module]) -> list[Secret]:
    merged: dict[str, Secret] = {}
    for module in modules:
        for s in scan(module):
            merged.setdefault(s.value, s)
    return sorted(merged.values(), key=lambda s: (SEVERITIES.index(s.severity), s.rule))


def redact(text: str) -> str:
    """Remove anything secret-looking before text leaves the machine."""
    for rule in RULES:
        text = rule.pattern.sub(f"[{rule.name}]", text)
    text = _BASIC.sub("Basic [redacted]", text)

    for start, key, value in reversed(list(_assignments(text))):
        if _SECRET_KEY.search(key):
            text = text[:start] + "[redacted]" + text[start + len(value) :]
    # A snippet may cut a credential in half, where no rule recognises it any more.
    text = re.sub(rf"((?:{_SECRET_KEY.pattern})\w*[\"']?\s*[:=]\s*[\"'`])[^\"'`]*$", r"\1[redacted]", text, flags=re.I)
    return _OPAQUE.sub("[redacted]", text)
