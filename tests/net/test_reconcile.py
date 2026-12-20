from __future__ import annotations

from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from reconcile import count_tunnels, main, reconcile

TUNNEL = "1797730239.123 172.30.0.5 backend CONNECT api.openai.com:443 200 4512"


def test_equality_case_zero_equals_zero() -> None:
    result = reconcile([], 0)
    assert result.matches
    assert (result.squid_tunnels, result.audit_successes) == (0, 0)


def test_mismatch_is_detected_both_ways() -> None:
    assert not reconcile([TUNNEL], 0).matches
    assert not reconcile([], 1).matches
    assert reconcile([TUNNEL, TUNNEL], 2).matches


@pytest.mark.parametrize(
    "line",
    [
        "1797730239.123 172.30.0.5 backend CONNECT example.com:443 403 3900",
        "1797730239.123 172.30.0.5 - CONNECT api.openai.com:443 407 3900",
        "1797730239.123 172.30.0.5 other CONNECT api.openai.com:443 200 10",
        "1797730239.123 172.30.0.5 backend GET http://api.openai.com/ 200 10",
        "1797730239.123 127.0.0.1 - - error:transaction-end-before-headers 0 0",
    ],
)
def test_only_successful_backend_tunnels_count(line: str) -> None:
    counts = count_tunnels([line])
    assert counts.tunnels == 0
    assert counts.other == 1


def test_malformed_and_blank_lines() -> None:
    counts = count_tunnels(["", "   ", "garbage", TUNNEL + " extra"])
    assert counts == type(counts)(tunnels=0, other=0, malformed=2)


def test_negative_audit_count_rejected() -> None:
    with pytest.raises(ValueError, match="negative"):
        reconcile([], -1)


@given(st.integers(min_value=0, max_value=50), st.integers(min_value=0, max_value=50))
def test_matches_iff_counts_equal(tunnels: int, audit: int) -> None:
    assert reconcile([TUNNEL] * tunnels, audit).matches is (tunnels == audit)


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    log = tmp_path / "access.log"
    assert main(["--squid-log", str(log), "--audit-success-count", "0"]) == 0
    assert "RECONCILE OK squid_tunnels=0 audit_successes=0" in capsys.readouterr().out
    log.write_text(TUNNEL + "\n", encoding="utf-8")
    assert main(["--squid-log", str(log), "--audit-success-count", "0"]) == 1
    assert "RECONCILE MISMATCH squid_tunnels=1" in capsys.readouterr().out
    assert main(["--squid-log", str(log), "--audit-success-count", "-3"]) == 2
    assert main(["--squid-log", str(tmp_path), "--audit-success-count", "0"]) == 2
