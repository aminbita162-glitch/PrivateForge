"""Worker sandbox (C8 D2): every job body runs as a disposable subprocess.

The subprocess hard-caps itself first (app.workers.rlimit: RLIMIT_AS for a
memory hog, RLIMIT_CPU for a spin, RLIMIT_NPROC for a fork storm, RLIMIT_NOFILE)
and then execs the task, so no preexec_fn is needed and the limits hold under
threads. On top of the caps there is a wall-clock deadline: a violation or
overrun ends in SIGKILL and the job result is ERROR (fail-closed). The payload
travels over stdin; it contains file ids, mime types and sandbox-local temp
paths only, never content (P7).
"""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

#: The sandboxed task entry point (python -m app.workers.task).
TASK_MODULE: Final = "app.workers.task"
#: The self-limiting bootstrap (python -m app.workers.rlimit).
LIMIT_MODULE: Final = "app.workers.rlimit"
KILL_WAIT_S: Final = 10.0


@dataclass(frozen=True)
class SandboxSpec:
    """Limits of one job (C8: image 60 s, document 180 s, pids 128)."""

    timeout_s: float
    #: Address space, not memory: both OCR engines reserve far more than they touch (a full-HD
    #: screenshot reserves about 820 MB and uses about 620 MB). The 1 GB of the container bounds the
    #: memory itself (C8); tests/corpora/ocr_limits.py proves that a picture fits into both.
    memory_bytes: int = 1536 * 1024 * 1024
    cpu_seconds: int = 55
    max_processes: int = 128
    max_open_files: int = 256


#: C8: image 60 s, document 180 s.
IMAGE_LIMIT_S: Final = 60.0
DOCUMENT_LIMIT_S: Final = 180.0


@dataclass(frozen=True)
class SandboxResult:
    ok: bool
    returncode: int
    killed_by_timeout: bool


class SandboxLimitError(Exception):
    """The sandboxed body was killed or failed; the message has no content."""


def sandbox_env() -> dict[str, str]:
    """Only what the body needs; no setting and no secret path of the worker."""
    keep = ("PATH", "HOME", "LC_ALL", "PYTHONPATH", "TESSDATA_PREFIX")
    # One thread per library: thread pools multiply the address space the limit counts.
    threads = (
        "OMP_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "OMP_THREAD_LIMIT",
        "OPENCV_FOR_THREADS_NUM",
    )
    single = dict.fromkeys(threads, "1")
    # onnxruntime carries a telemetry client; R-014 allows none.
    quiet = {"ORT_DISABLE_TELEMETRY": "1"}
    return {**{name: os.environ[name] for name in keep if name in os.environ}, **single, **quiet}


def limit_argv(spec: SandboxSpec, command: list[str]) -> list[str]:
    """Bootstrap argv: the rlimit module applies the caps, then execs `command`."""
    return [
        sys.executable,
        "-m",
        LIMIT_MODULE,
        "--as",
        str(spec.memory_bytes),
        "--cpu",
        str(spec.cpu_seconds),
        "--nproc",
        str(spec.max_processes),
        "--nofile",
        str(spec.max_open_files),
        "--",
        *command,
    ]


def run_argv(argv: list[str], spec: SandboxSpec, payload: bytes) -> SandboxResult:
    """Run one sandboxed argv to completion (blocking); kill on deadline."""
    process = subprocess.Popen(  # noqa: S603 - fixed argv from constants; stdin payload only
        argv,
        stdin=subprocess.PIPE,
        # Parser output could quote the file, so it is never read (R-063).
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=sandbox_env(),
        start_new_session=True,
    )
    timed_out = False
    try:
        process.communicate(payload, timeout=spec.timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        # The whole group: a body that forked (OCR binary, fork storm) leaves nothing behind.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait(timeout=KILL_WAIT_S)
    return SandboxResult(
        ok=process.returncode == 0 and not timed_out,
        returncode=process.returncode,
        killed_by_timeout=timed_out,
    )


def run_sandboxed(kind: str, payload: Mapping[str, object], spec: SandboxSpec) -> SandboxResult:
    """Run one job body (the task module) under the sandbox limits."""
    command = [sys.executable, "-m", TASK_MODULE, "--kind", kind]
    body = json.dumps(dict(payload)).encode("utf-8")
    return run_argv(limit_argv(spec, command), spec, body)


def check(result: SandboxResult) -> None:
    """Raise SandboxLimitError unless the body finished cleanly."""
    if not result.ok:
        reason = "timeout" if result.killed_by_timeout else f"rc={result.returncode}"
        raise SandboxLimitError(f"sandboxed body failed ({reason})")
