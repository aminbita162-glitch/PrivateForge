from __future__ import annotations

import struct

import pytest

from probe import build_query, main, parse_response


def _answer(query_id: int, rcode: int, records: list[tuple[int, bytes]]) -> bytes:
    question = build_query("api.example.test", query_id)[12:]
    header = struct.pack("!HHHHHH", query_id, 0x8180 | rcode, 1, len(records), 0, 0)
    body = b""
    for rtype, rdata in records:
        body += b"\xc0\x0c" + struct.pack("!HHIH", rtype, 1, 60, len(rdata)) + rdata
    return header + question + body


def _name(text: str) -> bytes:
    return b"".join(bytes([len(p)]) + p.encode() for p in text.split(".")) + b"\x00"


def test_query_layout() -> None:
    packet = build_query("api.openai.com.", 0x1234)
    assert packet[:2] == b"\x12\x34"
    assert packet[12:] == _name("api.openai.com") + b"\x00\x01\x00\x01"


def test_parse_cname_chain_and_addresses() -> None:
    packet = _answer(7, 0, [(5, _name("edge.example.test")), (1, bytes([192, 0, 2, 1]))])
    result = parse_response(packet, 7)
    assert result == {
        "rcode": "NOERROR",
        "a": 1,
        "cname": 1,
        "names": ["api.example.test", "edge.example.test"],
    }


def test_parse_refused() -> None:
    assert parse_response(_answer(9, 5, []), 9)["rcode"] == "REFUSED"


def test_response_id_must_match() -> None:
    with pytest.raises(ValueError, match="id mismatch"):
        parse_response(_answer(1, 0, []), 2)


def test_unknown_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["nope"]) == 2
    assert '"outcome": "ERROR"' in capsys.readouterr().out
    assert main([]) == 2
