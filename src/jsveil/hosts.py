"""Decide which hosts belong to the target."""

from __future__ import annotations

from urllib.parse import urlsplit

_MULTI_SUFFIX = {
    "ac", "co", "com", "edu", "gob", "gov", "gouv", "ltd", "me", "mil", "msk", "net", "ne", "nom", "or", "org",
    "plc", "sch",
}  # fmt: skip

# Shared platforms: a.vercel.app and b.vercel.app are different owners.
_SHARED = {
    "vercel.app", "netlify.app", "github.io", "herokuapp.com", "pages.dev", "workers.dev", "web.app",
    "firebaseapp.com", "azurewebsites.net", "cloudfront.net", "amazonaws.com", "onrender.com", "fly.dev",
    "supabase.co", "blob.core.windows.net", "appspot.com", "run.app", "ngrok.io", "surge.sh",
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


def site(host: str) -> str:
    """Registrable domain, close enough for scoping without the public suffix list."""
    parts = host.lower().strip(".").split(".")
    if len(parts) <= 2 or parts[-1].isdigit() or ":" in host:
        return host.lower()
    for shared in _SHARED:
        if host.endswith("." + shared):
            keep = len(shared.split(".")) + 1
            return ".".join(parts[-keep:])
    if len(parts[-1]) == 2 and parts[-2] in _MULTI_SUFFIX:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def matches(host: str, domains: set[str] | list[str]) -> bool:
    return any(host == d or host.endswith("." + d) for d in domains)


def is_local(host: str) -> bool:
    return host in ("localhost", "127.0.0.1", "0.0.0.0", "::1") or host.endswith((".localhost", ".local"))


class HostScope:
    """In scope: the target's own site plus whatever the user added explicitly."""

    def __init__(self, base_url: str | None, extra: list[str] | None = None):
        self.base_host = hostname(base_url)
        self.extra = [h.lower().removeprefix("*.") for h in extra or []]

    def contains(self, host: str) -> bool:
        if matches(host, self.extra):
            return True
        if self.base_host:
            return host == self.base_host or site(host) == site(self.base_host)
        # Local files without a target: accept everything that is not a well-known third party.
        return not matches(host, THIRD_PARTY) and not matches(host, REFERENCE)
