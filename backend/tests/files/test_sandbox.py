"""Sandbox tests (C8 D10): limit violations kill the job, fail-closed.

Each body is a real subprocess under real rlimits: a memory hog, a CPU spin,
a fork bomb attempt and a wall-clock overrun all end with the job marked
failed; nothing escapes and nothing hangs the worker.
"""

from __future__ import annotations

import sys

import pytest

from app.workers.sandbox import (
    SandboxLimitError,
    SandboxResult,
    SandboxSpec,
    check,
    limit_argv,
    run_argv,
)

BASE: SandboxSpec = SandboxSpec(timeout_s=30.0, cpu_seconds=25)
SMALL_MEMORY: SandboxSpec = SandboxSpec(
    timeout_s=30.0, cpu_seconds=25, memory_bytes=128 * 1024 * 1024
)
SHORT_CPU: SandboxSpec = SandboxSpec(timeout_s=30.0, cpu_seconds=2)
FEW_PROCESSES: SandboxSpec = SandboxSpec(timeout_s=30.0, cpu_seconds=25, max_processes=16)
SHORT_TIMEOUT: SandboxSpec = SandboxSpec(timeout_s=2.0, cpu_seconds=25)


def run_code(code: str, spec: SandboxSpec) -> SandboxResult:
    return run_argv(limit_argv(spec, [sys.executable, "-c", code]), spec, b"{}")


def test_memory_hog_is_killed_by_the_address_space_limit() -> None:
    code = (
        "chunks = []\n"
        "try:\n"
        "    while True:\n"
        "        chunks.append(b'x' * 16 * 1024 * 1024)\n"
        "except MemoryError:\n"
        "    raise SystemExit(3)\n"
    )
    result = run_code(code, SMALL_MEMORY)
    assert not result.ok
    assert not result.killed_by_timeout
    with pytest.raises(SandboxLimitError):
        check(result)


def test_cpu_spin_is_stopped_by_the_cpu_limit() -> None:
    result = run_code("while True:\n    pass\n", SHORT_CPU)
    assert not result.ok
    assert not result.killed_by_timeout
    assert result.returncode < 0, "the kernel signal must be visible in the return code"
    with pytest.raises(SandboxLimitError):
        check(result)


def test_fork_bomb_attempt_is_contained() -> None:
    code = (
        "import subprocess, sys\n"
        "spawned = 0\n"
        "for _ in range(500):\n"
        "    try:\n"
        "        subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(3)'])\n"
        "        spawned += 1\n"
        "    except OSError:\n"
        "        raise SystemExit(4)\n"
        "raise SystemExit(5)\n"
    )
    result = run_code(code, FEW_PROCESSES)
    assert not result.ok, "the process cap must stop the fork storm"
    with pytest.raises(SandboxLimitError):
        check(result)


def test_wall_clock_overrun_is_killed() -> None:
    result = run_code("import time\ntime.sleep(60)\n", SHORT_TIMEOUT)
    assert not result.ok
    assert result.killed_by_timeout
    with pytest.raises(SandboxLimitError):
        check(result)


def test_a_clean_body_passes() -> None:
    result = run_argv(limit_argv(BASE, [sys.executable, "-c", "print('ok')"]), BASE, b"{}")
    assert result.ok
    assert not result.killed_by_timeout
    check(result)
