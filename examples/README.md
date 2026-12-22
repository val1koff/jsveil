# Example: OWASP Juice Shop

[Juice Shop](https://owasp.org/www-project-juice-shop/) is a deliberately vulnerable shop made for training,
so it is a legal target. [`juice-shop/`](juice-shop) holds the unedited output of one scan of version 20.5.0:

```bash
docker run -d -p 127.0.0.1:3000:3000 bkimminich/juice-shop:v20.5.0
jsveil scan http://localhost:3000 -o examples/juice-shop
```

| File | |
|---|---|
| [`report.md`](juice-shop/report.md) | the readable report, start here |
| [`openapi/localhost_3000.json`](juice-shop/openapi/localhost_3000.json) | import this into Burp Suite |
| [`burp-scope.json`](juice-shop/burp-scope.json) | target scope for Burp |
| [`urls.txt`](juice-shop/urls.txt) | plain URL list |
| [`report.json`](juice-shop/report.json) | everything, with the reason for each decision |

## What came out

99 endpoints from 20 scripts, without logging in or clicking anything. Among them:

- `POST /rest/user/login` with `email`, `password`, `oauth`
- `POST /api/Users/` with all five registration fields
- `GET /rest/admin/application-configuration`, which answers without authentication
- `GET /redirect?to=`, tagged `url-parameter` as a candidate for an open redirect
- `POST /rest/memories`, tagged `file-upload`

And one potential secret, `testingPassword` in `main.js`. The report masks it; `--reveal-secrets` shows
`IamUsedForTesting`. Together with the `testingUsername` next to it in the code, it logs in to the shop.
That is one of Juice Shop's intended vulnerabilities.

## Is it right?

The server's source is public, so the map can be checked against the routes it registers.
[`verify.py`](juice-shop/verify.py) does that.

**94 of the 99 endpoints are real server routes.** The other five:

| Endpoint | Why |
|---|---|
| `GET? /file-upload` | real path, but the method is a guess (hence the `?`); the server expects POST |
| `GET /assets/i18n/{}.json` | a real request, for a translation file and not an API |
| `POST /rest/user/erasure-request` | still in the frontend code, no longer on the server |
| `GET? /socket.io` | real, but served by the WebSocket library and not by a route in `server.js` |
| `GET {baseUrl}/api` | belongs to a bundled blockchain library; not exported to Burp because its host is unknown |

**54 server routes are not in the map.** Most are database operations that the server generates automatically and
the frontend never calls, such as `DELETE /api/Users/{id}`. The rest are server-rendered pages, monitoring and
easter eggs. A tool that reads the frontend cannot see those.
Knowing `GET /api/Users/{id}`, trying the other methods on it is the obvious next step.

`jsveil replay` then sent the 52 read-only requests through an intercepting proxy (mitmproxy). All 52 were answered.
