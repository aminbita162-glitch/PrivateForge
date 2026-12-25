"""Honeytoken canary (C7.4, ADR-020, ADD-20): decoys must not leave and must not be stored.

Uses the application with the mock provider, which records outgoing payloads in memory, on the
scratch database of PF_CHAT_TEST_DB.

- Lexical decoys (real formats, broken checksums) are typed into messages and titles. They
  must be absent from every payload, every log line and the raw database.
- Semantic decoys (invented facts) go into a LOCAL_ONLY conversation. They must be absent from
  every payload and from the answers and searches of another user.

Any hit is a critical alert and opens the outbound circuit until the owner acknowledges it
with `pfctl budget reset`. The names of the decoys are printed, never their values.

Usage: scripts/net.sh db (or, with its environment, python tests/privacy/nightly_canary.py)
"""

from __future__ import annotations

import asyncio
import io
import sys
import tempfile
import uuid
from collections.abc import Mapping
from pathlib import Path

import structlog
from sqlalchemy import text

from app.core.logging import configure_logging
from app.db.uuid7 import new_id
from app.services.chat.service import SendRequest
from app.services.privacy.honeytokens import Honeytoken, lexical_decoys, semantic_decoys
from app.services.usage.budget import TRIP_HONEYTOKEN
from chat_env import Env, running_env

CIRCUIT_REASON = TRIP_HONEYTOKEN
#: Every table as text; bytea values as hex.
DUMP = (
    "SELECT tablename, table_to_xml(to_regclass('public.' || quote_ident(tablename)),"
    " true, false, '')::text FROM pg_tables WHERE schemaname = 'public'"
)

log = structlog.get_logger("app.canary")


async def dump_tables(env: Env) -> dict[str, str]:
    """The raw content of the database, table by table."""
    async with env.owner.begin() as conn:
        await conn.execute(text("SET LOCAL xmlbinary = 'hex'"))
        return {str(row[0]): str(row[1]) for row in await conn.execute(text(DUMP))}


def hits(decoys: tuple[Honeytoken, ...], places: Mapping[str, str]) -> list[str]:
    """`place: decoy name` for every decoy found as text or as hex."""
    found: list[str] = []
    for place, content in places.items():
        lowered = content.lower()
        for decoy in decoys:
            if decoy.value in content or decoy.value.encode().hex() in lowered:
                found.append(f"{place}: {decoy.family}/{decoy.name}")
    return found


async def _ask(env: Env, user: uuid.UUID, where: uuid.UUID, content: str) -> str:
    source = await env.chat.send(user, where, SendRequest(key=f"key-{new_id()}", content=content))
    try:
        return b"".join([frame async for frame in source.frames()]).decode()
    finally:
        source.close()


async def _conversation(env: Env, user: uuid.UUID, title: str, sensitivity: str) -> uuid.UUID:
    view = await env.chat.conversations.create(
        user, title=title, sensitivity=sensitivity, profile_id=None
    )
    return view.row.id


async def run_canary(env: Env, logs: io.StringIO) -> list[str]:
    """Plant the decoys, look everywhere, and open the circuit when one is found."""
    lexical, semantic = lexical_decoys(), semantic_decoys(3)
    mock = env.chat._parts.registry.mock
    if mock is None:
        msg = "the canary needs the mock provider"
        raise RuntimeError(msg)
    owner, other = (await env.user()).id, (await env.user()).id
    local = await _conversation(env, owner, "local", "LOCAL_ONLY")
    for fact in semantic:
        await _ask(env, owner, local, fact.value)
    for decoy in lexical:
        shared = await _conversation(env, owner, f"about {decoy.value}", "SENSITIVE")
        await _ask(env, owner, shared, f"please check {decoy.value} for me")
        await _ask(env, owner, shared, "and once more")
    elsewhere = await _conversation(env, other, "elsewhere", "SENSITIVE")
    answers = await _ask(env, other, elsewhere, "What do you know about the archive?")
    results = [str(await env.chat.conversations.search(other, word)) for word in ("keys", "days")]
    payloads = "\n".join(turn.content for item in mock.payloads for turn in item.turns)
    if not payloads:
        msg = "nothing was sent: the canary would prove nothing"
        raise RuntimeError(msg)
    places = {"payload": payloads, "logs": logs.getvalue()}
    tables = {f"table {name}": dump for name, dump in (await dump_tables(env)).items()}
    found = hits(lexical, places | tables)
    # Messages are encrypted, so a readable fact in a table is a leak as well.
    found += hits(semantic, places | tables | {"other user": answers + "".join(results)})
    if found:
        log.critical("privacy.honeytoken_found", places=found)
        await env.budget.open_circuit(CIRCUIT_REASON)
    return found


async def main() -> int:
    logs = io.StringIO()
    with tempfile.TemporaryDirectory() as directory:
        async with running_env(Path(directory), worker_pool=True) as env:
            configure_logging(stream=logs)
            found = await run_canary(env, logs)
    for line in found:
        sys.stderr.write(f"nightly_canary: ALERT {line}\n")
    sys.stdout.write(f"nightly_canary: {'FAIL' if found else 'PASS'} ({len(found)} hits)\n")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
