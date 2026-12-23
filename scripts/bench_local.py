"""Benchmark of local candidate models for the owner's choice (Phase 11 D3).

The owner names the models; this tool only measures and never recommends one. Standard
library only, so it can run inside the backend container, the only place besides the worker
that reaches the model server:

    docker compose --profile full exec -T backend python - --model NAME [--model NAME ...] \\
        < scripts/bench_local.py

All prompts are synthetic. The quality notes are simple checks plus the start of each answer;
the judgement is the owner's.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPConnection, HTTPException
from typing import Final
from urllib.parse import urlsplit

DEFAULT_URL: Final = "http://ollama:11434"
TIMEOUT_S: Final = 600.0
MAX_TOKENS: Final = 400
EXCERPT_CHARS: Final = 160
NANOSECONDS: Final = 1_000_000_000
#: Share of the letters that must be Persian (Arabic script) in a Persian answer.
PERSIAN_SHARE: Final = 0.7
SUMMARY_WORDS: Final = 60


def persian_share(text: str) -> float:
    letters = [char for char in text if char.isalpha()]
    return sum("\u0600" <= char <= "\u06ff" for char in letters) / max(len(letters), 1)


def note_coding(answer: str) -> str:
    return "defines a function" if "def " in answer else "no Python function found"


def note_summary(answer: str) -> str:
    words = len(answer.split())
    facts = sum(fact in answer.lower() for fact in ("tuesday", "backup", "14"))
    return f"{words} words (limit {SUMMARY_WORDS}), {facts} of 3 key facts"


def note_persian(answer: str) -> str:
    share = persian_share(answer)
    return f"{share:.0%} Persian letters{'' if share >= PERSIAN_SHARE else ' (wrong language)'}"


@dataclass(frozen=True)
class Task:
    name: str
    prompt: str
    note: Callable[[str], str]


TASKS: Final = (
    Task(
        "coding",
        "Write a Python function that returns the second largest distinct number of a list, or"
        " None when there is none. Explain it in two sentences.",
        note_coding,
    ),
    Task(
        "summary",
        f"Summarize in at most {SUMMARY_WORDS} words: The team met on Tuesday. The nightly backup"
        " failed twice because the disk was full. Retention is therefore reduced from 30 to 14"
        " days. A new disk is ordered. Until it arrives, someone checks the free space every"
        " morning. The restore test of last month was successful.",
        note_summary,
    ),
    Task(
        "persian",
        "به فارسی و در سه جمله توضیح بده که چرا پشتیبان گیری منظم از اطلاعات مهم است.",
        note_persian,
    ),
)


@dataclass(frozen=True)
class Result:
    model: str
    task: str
    first_token_s: float
    total_s: float
    load_s: float
    tokens: int
    tokens_per_s: float
    note: str
    excerpt: str


class BenchError(Exception):
    """The server did not answer the way a benchmark needs."""


def _number(value: object) -> int:
    return value if isinstance(value, int) else 0


def run_task(url: str, model: str, task: Task) -> Result:
    """One streamed answer, measured from the request to the closing line."""
    parts = urlsplit(url)
    body = {
        "model": model,
        "messages": [{"role": "user", "content": task.prompt}],
        "stream": True,
        "options": {"num_predict": MAX_TOKENS, "temperature": 0, "seed": 1},
    }
    connection = HTTPConnection(parts.hostname or "", parts.port or 80, timeout=TIMEOUT_S)
    texts: list[str] = []
    first: float | None = None
    last: dict[str, object] = {}
    start = time.monotonic()
    try:
        connection.request("POST", "/api/chat", json.dumps(body).encode("utf-8"))
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            msg = f"HTTP {response.status}"
            raise BenchError(msg)
        for line in response:
            last = json.loads(line)
            if "error" in last:
                msg = "the server reported an error"
                raise BenchError(msg)
            message = last.get("message")
            text = message.get("content") if isinstance(message, dict) else None
            if text:
                first = first or time.monotonic()
                texts.append(str(text))
    finally:
        connection.close()
    end = time.monotonic()
    if last.get("done") is not True:
        msg = "the answer is incomplete"
        raise BenchError(msg)
    tokens, duration = _number(last.get("eval_count")), _number(last.get("eval_duration"))
    answer = "".join(texts)
    return Result(
        model=model,
        task=task.name,
        first_token_s=(first or end) - start,
        total_s=end - start,
        load_s=_number(last.get("load_duration")) / NANOSECONDS,
        tokens=tokens,
        tokens_per_s=tokens * NANOSECONDS / duration if duration else 0.0,
        note=task.note(answer),
        excerpt=" ".join(answer.split())[:EXCERPT_CHARS],
    )


def report(results: Sequence[Result]) -> str:
    """Markdown: one table with the numbers, then the start of every answer."""
    lines = [
        "| model | task | first token s | total s | load s | tokens | tokens/s | quality note |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    lines += [
        f"| {item.model} | {item.task} | {item.first_token_s:.2f} | {item.total_s:.2f}"
        f" | {item.load_s:.2f} | {item.tokens} | {item.tokens_per_s:.1f} | {item.note} |"
        for item in results
    ]
    lines.append("")
    lines += [f"- {item.model} / {item.task}: {item.excerpt}" for item in results]
    lines += ["", "The choice of a model is an owner decision; this report ranks nothing."]
    return "\n".join(lines) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark local candidate models.")
    parser.add_argument("--model", action="append", required=True, help="candidate; repeatable")
    parser.add_argument("--url", default=os.environ.get("PF_OLLAMA_URL", DEFAULT_URL))
    args = parser.parse_args(argv)
    results: list[Result] = []
    failed = False
    for model in args.model:
        for task in TASKS:
            try:
                results.append(run_task(args.url, model, task))
            except (BenchError, HTTPException, OSError, ValueError) as exc:
                failed = True
                sys.stderr.write(f"FAIL: {model} / {task.name}: {exc or type(exc).__name__}\n")
    sys.stdout.write(report(results))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
