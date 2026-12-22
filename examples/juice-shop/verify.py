"""Compare the map with the routes that Juice Shop's server really registers.

docker cp "$(docker create bkimminich/juice-shop:v20.5.0)":/juice-shop/build/server.js .
python examples/juice-shop/verify.py server.js
"""

import json
import re
import sys
from pathlib import Path


def shape(path: str) -> str:
    return re.sub(r":\w+|\{[^}]+\}", "{}", path).rstrip("/").lower()


server = Path(sys.argv[1]).read_text()
report = json.loads(Path(__file__).with_name("report.json").read_text())

routes = {
    (method.upper(), shape(path))
    for method, paths in re.findall(r"app\.(get|post|put|patch|delete)\((\[[^\]]*\]|'[^']+')", server)
    for path in re.findall(r"'([^']+)'", paths)  # app.get(['/a', '/b'], ...) registers both
}
for model in re.findall(r"\{ name: '(\w+)', exclude", server):  # REST resources generated from database models
    base = f"/api/{model}s".lower()
    routes |= {("GET", base), ("POST", base)} | {(m, base + "/{}") for m in ("GET", "PUT", "DELETE")}
found = {(e["method"], shape(e["path"])) for e in report["endpoints"]}

print(f"{len(found)} endpoints in the map, {len(found & routes)} of them registered by the server")
print("\nIn the map, not on the server:")
print(*(f"  {m} {p}" for m, p in sorted(found - routes)), sep="\n")
print("\nOn the server, not in the map:")
print(*(f"  {m} {p}" for m, p in sorted(routes - found, key=lambda r: r[::-1])), sep="\n")
