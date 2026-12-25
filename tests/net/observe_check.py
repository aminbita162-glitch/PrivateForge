"""Questions of tests/net/observe_test.sh, asked from the network net_observe (standard library)."""

from __future__ import annotations

import http.client
import json
import sys
import time
from collections import Counter
from collections.abc import Callable
from typing import Any, Final
from urllib.parse import urlencode

DEADLINE_S: Final = 90.0
#: The gateway logs to its volume instead (docs/operations.md section 2).
SERVICES: Final = {"backend", "worker", "caddy", "postgres", "unbound"}


def ask(host: str, path: str, method: str = "GET", body: object = None) -> tuple[int, Any]:
    connection = http.client.HTTPConnection(host, timeout=15)
    try:
        data = None if body is None else json.dumps(body)
        connection.request(method, path, data, {"Content-Type": "application/json"})
        answer = connection.getresponse()
        content = answer.read().decode()
    finally:
        connection.close()
    try:
        return answer.status, json.loads(content)
    except ValueError:
        return answer.status, content


def until(name: str, check: Callable[[], object]) -> None:
    """The first scrape and the start of Loki take some seconds."""
    end = time.monotonic() + DEADLINE_S
    seen: object = None
    while time.monotonic() < end:
        try:
            seen = check()
        except (OSError, http.client.HTTPException, KeyError, TypeError) as exc:
            seen = repr(exc)
        if seen is True:
            sys.stdout.write(f"PASS: observe_test: {name}\n")
            return
        time.sleep(1)
    sys.stderr.write(f"FAIL: observe_test: {name}: {str(seen)[:500]}\n")
    raise SystemExit(1)


def value(expression: str) -> list[str]:
    _, body = ask("prometheus:9090", "/api/v1/query?" + urlencode({"query": expression}))
    return [item["value"][1] for item in body["data"]["result"]]


def logs() -> object:
    query = urlencode({"query": '{service=~".+"}', "limit": 5000, "since": "24h"})
    _, body = ask("loki:3100", f"/loki/api/v1/query_range?{query}")
    lines = Counter(
        (stream["stream"]["service"], *entry)
        for stream in body["data"]["result"]
        for entry in stream["values"]
    )
    services = {service for service, *_ in lines}
    twice = [line for line, count in lines.items() if count > 1]
    return True if services >= SERVICES and not twice else (sorted(services), twice[:2])


def panels(source: str, expression: str) -> object:
    question = {
        "from": "now-1h",
        "to": "now",
        "queries": [
            {
                "refId": "A",
                "datasource": {"uid": source},
                "expr": expression,
                "queryType": "range",
                "maxDataPoints": 100,
                "intervalMs": 15000,
            }
        ],
    }
    status, body = ask("grafana:3000", "/api/ds/query", "POST", question)
    if status != http.client.OK:
        return status, body
    frames = body["results"]["A"]["frames"]
    # Right after the start a frame has no columns yet.
    return any(column for frame in frames for column in frame["data"]["values"]) or body


def main() -> None:
    until("prometheus reads the backend", lambda: value('up{job="backend"}') == ["1"])
    until("the numbers of the backend are stored", lambda: len(value("pf_database_up")) == 1)
    until("the logs of every service are in loki, once", logs)
    until("grafana reads prometheus", lambda: panels("prometheus", "pf_database_up"))
    until("grafana reads loki", lambda: panels("loki", '{service="backend"}'))
    until(
        "the dashboard is there and cannot be changed",
        lambda: (
            ask("grafana:3000", "/api/dashboards/uid/privateforge")[1]["meta"]["canSave"] is False
        ),
    )
    login = {"user": "admin", "password": "admin"}
    until(
        "nobody can log in to grafana",
        lambda: ask("grafana:3000", "/login", "POST", login)[0] in range(400, 500),
    )
    until(
        "a visitor cannot administrate grafana",
        lambda: ask("grafana:3000", "/api/admin/settings")[0] in {401, 403},
    )


if __name__ == "__main__":
    main()
