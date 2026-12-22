# jsveil

**JavaScript attack surface mapper.** Point it at a site and it downloads every JS bundle, parses them,
and gives you a clean map of the API behind the frontend: endpoints, methods, parameters and possible
secrets, ready to import into Burp Suite.

![jsveil scanning the bundled demo app](docs/demo.svg)

The usual way to do this is a regex over the bundle. That finds `/api/users`, but also `MM/DD/YYYY`,
`image/svg+xml` and `America/New_York`, and it misses everything that is put together at run time.
jsveil reads the code instead:

```js
// what the minified bundle contains
const n = (m, p, b) => fetch("/api/v2" + p, { method: m, body: JSON.stringify(b) });
const o = { patch: (p, b) => n("PATCH", p, b) };
const l = (e, t) => o.patch(`/users/${e}/role`, { role: t, notify: !0 });
l(user.id, "owner");
```

```
PATCH /api/v2/users/{userId}/role    body: role = "owner", notify = true
```

## Install

Python 3.10 or newer.

```bash
pipx install git+https://github.com/val1koff/jsveil
```

## Use

```bash
# a live site: finds script tags, lazy chunks, imports and source maps
jsveil scan https://app.example.com -o out

# behind a login, with the API on another host, through Burp
jsveil scan https://app.example.com -o out \
  -H "Cookie: session=..." --scope api.example.net --proxy http://127.0.0.1:8080 --insecure

# files you already have
jsveil scan ./dist -o out --base-url https://app.example.com
```

Headers given with `-H` are sent to in-scope hosts only, never to a CDN.

`-o` writes:

| File | For |
|---|---|
| `openapi/<host>.json` | OpenAPI 3 definition per host, for Burp, Postman, or a scanner |
| `burp-scope.json` | target scope for Burp |
| `urls.txt` | one URL per line with sample values, for ffuf, httpx or nuclei |
| `report.md` | the readable report: endpoints, GraphQL operations, secrets, client routes |
| `report.json` | everything, including what was filtered and why |

Secrets are masked everywhere unless you pass `--reveal-secrets`.

## Into Burp Suite

**Professional:** start a new scan, choose **API scan** and upload `openapi/<host>.json`.
See PortSwigger's [requirements for API scans](https://portswigger.net/burp/documentation/scanner/api-scanning-reqs).

**Community, or to fill the site map:** send the recovered requests through Burp's proxy.

```bash
jsveil replay out/report.json --dry-run
```

```bash
jsveil replay out/report.json -H "Cookie: session=..."
```

Only GET, HEAD and OPTIONS requests are sent. `--unsafe-methods` adds POST, PUT, PATCH and DELETE with sample bodies.
**Those change data on the target.** Third-party hosts are never contacted.

**Scope:** in **Target → Scope settings**, load `burp-scope.json` from the options menu.

## Noise filter

Every candidate gets a score from 0 to 100 made of small rules, and every rule leaves its reason in the report:

```
100  POST /api/v2/admin/users/{userId}/impersonate
     +60 passed to an HTTP client; +40 API-style path; +10 writes data; +10 has query or body parameters; ...
  0  /static/img/logo.svg
     +20 bare string; -80 static asset or source file; -30 used for navigation or as a link
```

Scores below 50 are filtered; move the line with `--min-score` and inspect it with `--show-noise`.
Requests to analytics, payment and other vendor hosts are listed separately, and so are client-side routes.

### Optional: a language model as second opinion

Only candidates with a score between 15 and 85 are sent. The model can move them across the line but cannot
add endpoints. If it is unreachable or answers nonsense, the heuristic score stands.

```bash
# local, nothing leaves your machine
jsveil scan https://app.example.com --llm ollama --llm-model qwen3

# any OpenAI-compatible server
jsveil scan https://app.example.com --llm custom --llm-url http://localhost:8000/v1 --llm-model my-model

# Claude
pipx inject jsveil anthropic
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
jsveil scan https://app.example.com --llm claude --llm-model <model-id>
```

`--llm openai` and `--llm lmstudio` work too. API keys come from `JSVEIL_LLM_API_KEY` or `OPENAI_API_KEY`.
Remote models receive paths and short code snippets of the target. Detected secrets are redacted first, but
use a local model if the engagement forbids sharing code.

## How it works

```
fetch ──► parse ──► evaluate ──► extract ──► score ──► export
HTML,     tree-     constants,   fetch, XHR,  rules,    OpenAPI,
chunks,   sitter,   wrappers,    axios-like   optional  Burp scope,
source    scopes    modules      clients,     LLM       Markdown,
maps                             GraphQL, WS            JSON
```

- **Discovery** follows script tags, preloads, static and dynamic imports, Vite preload lists and webpack's
  chunk-name function, and uses original sources when a source map is published.
- **Evaluation** folds constants, templates, `concat`, `URLSearchParams`, `FormData` and object spreads. When
  a URL depends on a function parameter, it is worked out again from each call site, through wrappers,
  classes with inheritance, ES modules and webpack modules.
- **Nothing from the target is executed.** Bundles are only parsed.

### On real applications

Published npm packages of open-source frontends, version as noted, on a 4-core machine:

| Bundle | Size | Scripts | Endpoints | Filtered | Time |
|---|---|---|---|---|---|
| flowise-ui 3.1.4 | 9.7 MB | 335 | 249 | 332 | 8 s |
| n8n-editor-ui 3.7.2 | 29 MB | 686 | 846 | 397 | 35 s |

For comparison, a plain regex for quoted paths matches 1,434 distinct strings in flowise-ui. As a check for misses,
225 direct `client.get("/...")`-style calls were pulled out of that bundle separately, and all of them are in the map.
There is no ground truth for the rest, so treat the numbers as an indication and not as measured accuracy.

The test suite builds one demo app with esbuild, Vite and webpack and expects the same map from all three.

## Limits

- Paths that exist only at run time (from a config request or the server) show up as `{name}` or not at all.
- Methods marked `GET?` are guesses. Parameter types come from literals in the code.
- Secret findings are candidates. jsveil never tries a key against a service.
- No browser is started, so scripts added by a tag manager or behind bot protection are not seen.
  Save them and scan the folder.
- Burp skips OpenAPI operations with non-JSON bodies such as file uploads. `replay` sends them as plain form fields.

## Legal

For systems you own or have written permission to test. `scan` only downloads pages and scripts;
`replay` sends requests to the API. You are responsible for staying in scope.

## Development

```bash
git clone https://github.com/val1koff/jsveil && cd jsveil
python -m venv .venv && . .venv/bin/activate
pip install -e . --group dev
pytest -n auto && ruff check . && mypy
```

[MIT](LICENSE)
