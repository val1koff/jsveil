"""Decide which hosts belong to the target."""

from __future__ import annotations

from functools import cache
from urllib.parse import urlsplit

from publicsuffixlist import PublicSuffixList

# Every subdomain is a different customer, but the Public Suffix List does not say so.
_TENANTS = {
    "auth0.com", "okta.com", "oktapreview.com", "onelogin.com", "atlassian.net", "zendesk.com", "freshdesk.com",
    "salesforce.com", "force.com", "service-now.com", "sharepoint.com", "slack.com", "amazonaws.com", "run.app",
}  # fmt: skip

THIRD_PARTY = {
    "google-analytics.com", "googletagmanager.com", "googleapis.com", "gstatic.com", "google.com", "doubleclick.net",
    "facebook.com", "facebook.net", "twitter.com", "x.com", "linkedin.com", "youtube.com", "vimeo.com", "tiktok.com",
    "sentry.io", "segment.io", "segment.com", "mixpanel.com", "amplitude.com", "hotjar.com", "hotjar.io",
    "posthog.com", "rudderstack.com", "rudderlabs.com", "datadoghq.com", "datadoghq.eu", "newrelic.com",
    "nr-data.net", "bugsnag.com", "logrocket.io", "fullstory.com", "clarity.ms", "intercom.io", "intercom.com",
    "zendesk.com", "zdassets.com", "crisp.chat", "drift.com", "hubspot.com", "hs-scripts.com", "stripe.com",
    "paypal.com", "braintreegateway.com", "adyen.com", "recaptcha.net", "hcaptcha.com", "cloudflare.com",
    "jsdelivr.net", "unpkg.com", "cdnjs.cloudflare.com", "launchdarkly.com", "optimizely.com", "mapbox.com",
    "openstreetmap.org", "algolia.net", "algolianet.com", "auth0.com", "okta.com", "onesignal.com", "pusher.com",
    "yandex.ru", "yandex.net", "vk.com", "mail.ru", "gravatar.com", "statsigapi.net", "openai.com",
    "anthropic.com", "slack.com", "discord.com", "telegram.org", "microsoft.com", "microsoftonline.com",
    "live.com", "apple.com", "amazon.com",
}  # fmt: skip

# Hosts that show up in error messages, licences and schemas, never as an API.
REFERENCE = {
    "w3.org", "www.w3.org", "schema.org", "json-schema.org", "reactjs.org", "react.dev", "fb.me", "legacy.reactjs.org",
    "vuejs.org", "angular.io", "angular.dev", "nextjs.org", "svelte.dev", "redux.js.org", "redux-toolkit.js.org",
    "github.com", "raw.githubusercontent.com", "gitlab.com", "stackoverflow.com", "developer.mozilla.org",
    "mozilla.org", "npmjs.com", "www.npmjs.com", "nodejs.org", "wikipedia.org", "en.wikipedia.org", "mui.com",
    "material-ui.com", "opensource.org", "apache.org", "www.apache.org", "creativecommons.org", "ietf.org",
    "tools.ietf.org", "datatracker.ietf.org", "whatwg.org", "ecma-international.org", "tc39.es", "bit.ly", "goo.gl",
    "git.io", "momentjs.com", "lodash.com", "axios-http.com", "tailwindcss.com", "codemirror.net", "example.com",
    "example.org", "example.net", "purl.org", "xmlns.com", "ns.adobe.com", "openxmlformats.org",
    "schemas.openxmlformats.org", "schemas.microsoft.com", "relaxng.org", "sheetjs.com", "medium.com",
    "docs.sentry.io", "mermaid.js.org", "katex.org", "readthedocs.io", "js.org", "drafts.csswg.org", "caniuse.com",
}  # fmt: skip


def hostname(url: str | None) -> str:
    if not url:
        return ""
    return (urlsplit(url if "//" in url else "//" + url).hostname or "").lower()


@cache
def _suffixes() -> PublicSuffixList:
    return PublicSuffixList()  # bundled with the package, never downloaded


@cache
def site(host: str) -> str:
    """The part of a host name that has one owner: ``acme.co.uk``, but ``bucket.s3.amazonaws.com``."""
    host = host.lower().strip(".")
    if ":" in host or host.rpartition(".")[2].isdigit() or matches(host, _TENANTS):
        return host
    return _suffixes().privatesuffix(host) or host


def matches(host: str, domains: set[str] | list[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def is_local(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".localhost", ".local"))


class HostScope:
    """In scope: the target's own site plus whatever the user added explicitly.

    ``strict`` narrows both to exact host names; ``*.example.com`` still means every subdomain.
    Without a target nothing is in scope by default: a bundle names plenty of other people's hosts.
    """

    def __init__(self, base_url: str | None, extra: list[str] | None = None, strict: bool = False):
        self.base_host = hostname(base_url)
        self.strict = strict
        self.exact: set[str] = set()
        self.domains: set[str] = set()
        for entry in extra or []:
            name = entry.lower().removeprefix("*.")
            (self.exact if strict and name == entry.lower() else self.domains).add(name)

    def contains(self, host: str) -> bool:
        if not host:
            return False
        if host == self.base_host or host in self.exact or matches(host, self.domains):
            return True
        return bool(self.base_host) and not self.strict and site(host) == site(self.base_host)
