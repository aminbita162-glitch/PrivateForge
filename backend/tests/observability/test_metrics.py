"""Text format, fixed labels and the endpoint (Phase 15 D2)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from sqlalchemy.exc import OperationalError

from app.core.metrics import Counter, Histogram, Reading, Registry
from app.services.files.images import Reading as OcrReading
from app.services.files.images import Word
from app.services.observability.chainwatch import INTERVAL_S, RETRY_S, ChainWatch
from app.services.providers.base import ErrorCode, StreamError
from app.services.usage.budget import WindowStatus
from app.workers.metrics import WorkerMetrics
from tests.chat.conftest import ListProvider
from tests.chat_api.conftest import Site

LINE = re.compile(r'^[a-z_]+(\{[a-z]+="[^"\\\n]*"(,[a-z]+="[^"\\\n]*")*\})? (\+Inf|[0-9.e+-]+)$')


async def scrape(site: Site, **headers: str) -> httpx.Response:
    names = {name.replace("_", "-"): value for name, value in headers.items()}
    transport = httpx.ASGITransport(app=site.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://backend:8000") as client:
        return await client.get("/metrics", headers=names)


def test_the_text_format() -> None:
    registry = Registry()
    seen = registry.add(Counter("seen_total", "Seen.", {"kind": ("a",)}))
    plain = registry.add(Counter("plain_total", "Plain."))
    times = registry.add(Histogram("wait_seconds", "Wait.", bounds=(0.5, 1.0)))
    seen.inc(kind="a")
    seen.inc(2.5, kind="somebody@example.org")
    plain.inc()
    for value in (0.5, 0.75, 9.0):
        times.observe(value)
    assert registry.render([Reading("now", "Now.", ((0.25, {"x": "y"}),))]).splitlines() == [
        "# HELP seen_total Seen.",
        "# TYPE seen_total counter",
        'seen_total{kind="a"} 1',
        'seen_total{kind="other"} 2.5',
        "# HELP plain_total Plain.",
        "# TYPE plain_total counter",
        "plain_total 1",
        "# HELP wait_seconds Wait.",
        "# TYPE wait_seconds histogram",
        'wait_seconds_bucket{le="0.5"} 1',
        'wait_seconds_bucket{le="1"} 2',
        'wait_seconds_bucket{le="+Inf"} 3',
        "wait_seconds_sum 10.25",
        "wait_seconds_count 3",
        "# HELP now Now.",
        "# TYPE now gauge",
        'now{x="y"} 0.25',
    ]


def test_wrong_labels_are_a_mistake_of_the_program() -> None:
    with pytest.raises(ValueError, match="labels of seen_total"):
        Counter("seen_total", "Seen.", {"kind": ("a",)}).inc(other="a")


async def test_an_answer_is_counted_without_content(site: Site) -> None:
    conversation = await site.conversation(title="PFCANARY")
    await site.send(conversation, {"content": "PFCANARY pfcanary@example.org"})
    await site.browser.get("/conversations/pfcanary")
    reply = await scrape(site)
    assert reply.status_code == 200
    assert reply.headers["content-type"].startswith("text/plain; version=0.0.4")
    lines = reply.text.splitlines()
    assert all(line.startswith("#") or LINE.fullmatch(line) for line in lines)
    assert "pfcanary" not in reply.text.lower()
    assert conversation not in reply.text
    values = dict(line.rsplit(" ", 1) for line in lines if not line.startswith("#"))
    assert values['pf_provider_answers_total{provider="mock",outcome="ok"}'] == "1"
    assert values['pf_redactions_total{kind="EMAIL"}'] == "1"
    assert values["pf_redacted_answers_total"] == "1"
    assert values["pf_platform_overhead_seconds_count"] == "1"
    for name in ("first", "last"):
        assert f'pf_provider_{name}_token_seconds_count{{provider="mock"}} 1' in lines
    assert int(values['pf_tokens_total{provider="mock",direction="in"}']) > 0
    assert float(values['pf_cost_usd_total{provider="mock"}']) > 0
    assert values["pf_keys_unlocked"] == "1"
    assert values["pf_active_streams"] == "0"
    assert 'pf_key_used_ratio{kind="DEK_GLOBAL"}' in values
    assert 'pf_circuit_open{reason="burn_rate"}' in values
    assert 'pf_budget_used_ratio{window="monthly"}' in values
    assert "pf_index_bytes" in values
    route = '{route="/api/v1/conversations/{conversation_id}/messages",status="2xx"}'
    assert values[f"pf_http_requests_total{route}"] == "1"


async def test_errors_are_counted_by_code(site: Site) -> None:
    site.use(ListProvider([StreamError(ErrorCode.PROVIDER_AUTH)]))
    await site.send(await site.conversation(), {"content": "hi"})
    await site.budget.open_circuit("honeytoken")
    await site.budget.open_circuit("unknown reason")
    text = (await scrape(site)).text
    assert 'pf_provider_answers_total{provider="mock",outcome="PROVIDER_AUTH"} 1' in text
    assert 'pf_circuit_open{reason="honeytoken"} 1' in text
    assert 'pf_circuit_open{reason="other"} 1' in text
    assert "unknown reason" not in text


@pytest.mark.parametrize("name", ["x_forwarded_for", "via"])
async def test_nothing_is_answered_through_a_proxy(site: Site, name: str) -> None:
    assert (await scrape(site, **{name: "203.0.113.9"})).status_code == 404


async def test_it_answers_without_keys_and_without_a_database(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken() -> dict[str, int]:
        raise OperationalError("", {}, OSError())

    monkeypatch.setattr(site.app.state, "job_states", broken)
    site.world.app.state.key_manager.keys.lock()
    text = (await scrape(site)).text
    assert "pf_database_up 0" in text
    assert "pf_keys_unlocked 0" in text


async def test_numbers_of_the_worker_arrive_through_the_file(tmp_path: Path) -> None:
    path = tmp_path / "worker.prom"
    metrics = WorkerMetrics(path)
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    word = Word("PFCANARY", corners, 87.0, 1)
    metrics.picture([OcrReading("tesseract", "original", False, (word,))], reliable=True)
    text = path.read_text(encoding="ascii")
    assert 'pf_ocr_confidence_percent_bucket{engine="tesseract",le="90"} 1' in text
    assert 'pf_ocr_pictures_total{result="reliable"} 1' in text
    assert "PFCANARY" not in text
    assert path.stat().st_mode & 0o777 == 0o640
    WorkerMetrics(tmp_path / "missing" / "worker.prom").write()


def test_budget_ratio() -> None:
    def window(cap: int, spent: str) -> WindowStatus:
        start = datetime(2026, 1, 1, tzinfo=UTC)
        return WindowStatus("daily", start, Decimal(cap), Decimal(spent), Decimal(1))

    assert window(10, "4").used == Decimal("0.5")
    assert window(0, "4").used == 1


async def test_the_chains_are_verified_again_and_again() -> None:
    results: list[bool | Exception] = [True, False, OSError()]
    unlocked = False
    waits: list[float] = []

    async def verify() -> bool:
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    watch = ChainWatch({"audit_log": verify}, lambda: unlocked)
    states: list[dict[str, bool]] = []

    class FinishedError(Exception):
        pass

    async def sleep(seconds: float) -> None:
        nonlocal unlocked
        waits.append(seconds)
        states.append(dict(watch.intact))
        unlocked = True
        if len(waits) == 4:
            raise FinishedError

    with pytest.raises(FinishedError):
        await watch.run(sleep)
    assert waits == [RETRY_S, INTERVAL_S, INTERVAL_S, RETRY_S]
    assert states == [{}, {"audit_log": True}, {"audit_log": False}, {}]
