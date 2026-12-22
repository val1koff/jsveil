import base64
import json

import pytest

from conftest import run
from jsveil.secrets import redact

# Assembled at run time so that no scanner mistakes this file for a leak.
AWS = "AKIA" + "Q7DEMO5FAKE3KEY2"
STRIPE = "sk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"
STRIPE_PUBLIC = "pk_" + "live_" + "4eC39HqLyjWDarjtT1zdp7dc"
GOOGLE = "AIza" + "SyD3m0K3yD3m0K3yD3m0K3yD3m0K3yD3m0K"


def jwt(**claims: object) -> str:
    def part(data: object) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'HS256', 'typ': 'JWT'})}.{part(claims)}.c2lnbmF0dXJlLWRlbW8"


@pytest.mark.parametrize(
    ("value", "rule", "severity"),
    [
        (AWS, "AWS access key ID", "high"),
        (STRIPE, "Stripe secret key", "critical"),
        (STRIPE_PUBLIC, "Stripe publishable key", "info"),
        (GOOGLE, "Google API key", "low"),
        (jwt(role="anon", iss="supabase"), "JWT", "info"),
        (jwt(role="service_role", iss="supabase"), "JWT", "critical"),
        ("postgres://app:s3cr3tpw@db.acme.test/main", "Credentials in URL", "high"),
    ],
)
def test_known_formats(value: str, rule: str, severity: str) -> None:
    (secret,) = run(f"const a={{k:{value!r}}}").secrets
    assert (secret.rule, secret.severity, secret.value) == (rule, severity, value)


def test_named_credentials() -> None:
    (secret,) = run('const c={clientSecret:"x7Kq2mVw9pLz4RtB"}').secrets
    assert (secret.key, secret.severity) == ("clientSecret", "medium")


@pytest.mark.parametrize(
    "code",
    [
        'const t={passwordLabel:"Enter your password",password:"password"}',
        'const t={token:"common.auth.token"}',
        'const t={apiKey:"YOUR_API_KEY_123"}',
        'const t={apiKey:"my-api-key-12345"}',
        'const t={accessToken:"accessTokenV2"}',
        'const t={credential:"_credential_x81ka_27"}',
        'const t={tokenUrl:"/oauth2/token/v2"}',
        'const t={k:"eyJub3QiOiJhIGp3dCJ9.eyJicm9rZW4.abcdefghijkl"}',
        'if(e.key==="Password123!")x()',
    ],
)
def test_false_positives(code: str) -> None:
    assert run(code).secrets == []


def test_masked_unless_revealed() -> None:
    report = run(f"const a={STRIPE!r}")
    assert STRIPE not in json.dumps(report.to_dict())
    assert STRIPE in json.dumps(report.to_dict(reveal=True))


def test_redact_before_leaving_the_machine() -> None:
    text = f'a={AWS!r};b={{password:"hunter2hunter"}};c="Zx81kQ0aB7cD9eF2gH4iJ6kL8m";d={{secret:"cut-off-val'
    clean = redact(text)
    for leaked in (AWS, "hunter2", "Zx81", "cut-off"):
        assert leaked not in clean


def test_position_is_exact_with_non_ascii_text() -> None:
    (secret,) = run(f"/* привет */\nconst ключ={AWS!r}").secrets
    assert secret.location.line == 2


def test_password_made_of_words() -> None:
    """The real one from OWASP Juice Shop: no digit, no symbol, only the name gives it away."""
    (secret,) = run("class L{testingPassword=`IamUsedForTesting`}").secrets
    assert (secret.key, secret.severity) == ("testingPassword", "low")
    assert len(run('const c={adminPassword:"SuperSecretAdminKey!"}').secrets) == 1


@pytest.mark.parametrize(
    "code",
    [
        'const t={password:"Contraseña",e:{FORGOT_PASSWORD:"ForgotMyPasswordView"}}',
        'const t={externalSecret:"external-secrets",passwordHint:"MustContainDigit"}',
    ],
)
def test_labels_are_not_passwords(code: str) -> None:
    assert run(code).secrets == []


def test_rpc_provider_keys() -> None:
    own = "https://mainnet.infura.io/v3/" + "3f9a1c07" * 4
    shared = "https://rpc.ankr.com/eth/" + "9f7d929b018cdffb" + "338517efa06f5835" * 3  # ships with ethers.js
    (secret,) = run(f"const a={own!r},b={shared!r}").secrets
    assert (secret.rule, secret.value) == ("RPC provider key", own)
