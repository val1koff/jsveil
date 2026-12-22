import pytest

from jsveil.hosts import HostScope, site


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("api.eu.acme.com", "acme.com"),
        ("api.acme.co.uk", "acme.co.uk"),
        ("shop.acme.com.au", "acme.com.au"),
        ("localhost", "localhost"),
        ("10.0.0.1", "10.0.0.1"),
        ("::1", "::1"),
        # One customer per subdomain
        ("bucket.s3.amazonaws.com", "bucket.s3.amazonaws.com"),
        ("bucket.s3.eu-west-1.amazonaws.com", "bucket.s3.eu-west-1.amazonaws.com"),
        ("app.us-central1.run.app", "app.us-central1.run.app"),
        ("www.acme.vercel.app", "acme.vercel.app"),
        ("acme.eu.auth0.com", "acme.eu.auth0.com"),
        ("acme.okta.com", "acme.okta.com"),
        ("acme.atlassian.net", "acme.atlassian.net"),
    ],
)
def test_site(host: str, expected: str) -> None:
    assert site(host) == expected


def test_default_scope_is_the_whole_site() -> None:
    scope = HostScope("https://app.acme.com", ["api.partner.net"])
    assert all(map(scope.contains, ["app.acme.com", "pay.acme.com", "api.partner.net", "eu.api.partner.net"]))
    assert not any(map(scope.contains, ["acme.com.evil.net", "notacme.com", "partner.net", "169.254.169.254", ""]))


def test_strict_scope_is_exact() -> None:
    scope = HostScope("https://staging.acme.com", ["api.acme.com", "*.lab.acme.com"], strict=True)
    assert all(map(scope.contains, ["staging.acme.com", "api.acme.com", "a.lab.acme.com"]))
    assert not any(map(scope.contains, ["acme.com", "prod.acme.com", "v2.api.acme.com"]))


def test_nothing_is_in_scope_without_a_target() -> None:
    assert not HostScope(None).contains("api.acme.com")
    assert HostScope(None, ["acme.com"]).contains("api.acme.com")
