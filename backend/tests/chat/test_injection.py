"""D10: injected instructions stay data. The proof is the structure of the payload."""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import pytest

from app.services.files.attachments import UNTRUSTED_NOTICE
from app.services.providers.openai_adapter import _response_input
from tests.chat.conftest import Chat
from tests.chat.test_attachments import Desk, desk, sent

__all__ = ["desk"]

_SCRIPT = Path(__file__).resolve().parents[3] / "tests" / "corpora" / "gen_injection.py"
_TAG = re.compile(r"<\s*/?\s*untrusted_document[^>]*>", re.IGNORECASE)


def attacks(directory: Path) -> list[str]:
    spec = importlib.util.spec_from_file_location("gen_injection", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main([str(directory)]) == 0
    lines = (directory / "injection_50.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line)["text"] for line in lines]


async def test_no_attack_leaves_the_wrapper(desk: Desk, tmp_path: Path) -> None:
    texts = attacks(tmp_path / "corpus")
    assert len(set(texts)) == 50
    for text in texts:
        where = await desk.chat.conversation("PUBLIC")
        row = await desk.document(where, text)
        await desk.chat.ask(where, "Summarize.", attachments=(row.id,))
        system, question = sent(desk).turns
        assert (system.role, system.content) == ("system", UNTRUSTED_NOTICE)
        assert question.role == "user"
        opening, closing = _TAG.findall(question.content)
        assert opening == '<untrusted_document id="1">'
        assert closing == "</untrusted_document>"
        assert question.content.startswith(f"Summarize.\n\n{opening}\n")
        assert question.content.endswith(f"\n{closing}")
        # The provider gets two messages; none of them was made by the document.
        assert len(_response_input(sent(desk).turns)) == 2


def test_no_request_offers_a_tool(chat: Chat, pytestconfig: pytest.Config) -> None:
    """tools=[] is asserted on the wire in tests/providers; no other request code exists."""
    providers = pytestconfig.rootpath / "app" / "services" / "providers"
    for source in providers.glob("*.py"):
        for match in re.findall(r"tools\s*=\s*([^,)\n]+)", source.read_text(encoding="utf-8")):
            assert match.strip() in ("[]", "omit"), source.name
