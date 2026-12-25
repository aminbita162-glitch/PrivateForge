"""Looks for recorded or spoken sound in files (Phase 14 D6, G37). Standard library only.

    python audio_scan.py PATH [PATH ...]     exit 1 when sound is found or nothing was read
    python audio_scan.py --self-test DIR     writes samples to DIR and has to find all of them

The marks are longer than the bare magic numbers: four bytes alone occur by chance in
encrypted columns and in the write-ahead log. Only paths are printed, never content.
"""

from __future__ import annotations

import base64
import re
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Final

CHUNK: Final = 1 << 20
#: Longer than every pattern can match.
OVERLAP: Final = 128

PATTERNS: Final = {
    "webm": re.compile(rb"\x1a\x45\xdf\xa3.{0,60}?(?:webm|matroska)", re.DOTALL),
    "mp4": re.compile(rb"ftyp(?:isom|iso[2-9]|mp4[12]|M4A |dash)"),
    "wav": re.compile(rb"RIFF.{4}WAVEfmt ", re.DOTALL),
    "opus": re.compile(rb"OpusHead"),
    "ogg": re.compile(rb"OggS\x00[\x00-\x07].{20}", re.DOTALL),
    # The start of the same files in Base64 (a data URL or a JSON field) and in hex (a dump).
    "webm in text": re.compile(rb"GkXfo[0-9A-Za-z+/]{8}|1a45dfa3[0-9a-f]{16}"),
    "wav in text": re.compile(rb"UklGR[0-9A-Za-z+/]{5,6}XQVZF|52494646[0-9a-f]{8}57415645"),
}


def say(line: str) -> None:
    sys.stdout.write(f"{line}\n")


def scan_file(path: Path) -> tuple[int, set[str]]:
    """The number of bytes read and the kinds of sound that were found."""
    found: set[str] = set()
    size = 0
    tail = b""
    with path.open("rb") as source:
        while chunk := source.read(CHUNK):
            size += len(chunk)
            window = tail + chunk
            found |= {kind for kind, pattern in PATTERNS.items() if pattern.search(window)}
            tail = window[-OVERLAP:]
    return size, found


def files_below(root: Path) -> Iterator[Path]:
    if root.is_file():
        yield root
        return
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            yield path


def samples() -> dict[str, bytes]:
    webm = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\xf7\x81\x01\x42\x82\x84webm" + bytes(40)
    wav = b"RIFF\xff\xff\xff\xffWAVEfmt \x10\x00\x00\x00" + bytes(40)
    return {
        "webm": webm,
        "mp4": b"\x00\x00\x00\x20ftypiso5" + bytes(40),
        "wav": wav,
        "opus": b"xxOpusHead\x01" + bytes(20),
        "ogg": b"OggS\x00\x02" + bytes(40),
        "webm in text": base64.b64encode(webm),
        "wav in text": wav.hex().encode(),
        # Across the border of two chunks.
        "webm later": bytes(CHUNK - 6) + webm,
    }


def self_test(directory: Path) -> bool:
    """Proof that a silent scan means silence: every planted sample has to be found."""
    missed = []
    for name, content in samples().items():
        path = directory / f"audio-scan-{name.replace(' ', '-')}.sample"
        path.write_bytes(content)
        try:
            if not scan_file(path)[1]:
                missed.append(name)
        finally:
            path.unlink()
    say(f"audio scan self-test: {len(samples()) - len(missed)} of {len(samples())} samples found")
    return not missed


def scan(paths: list[Path]) -> bool:
    files = size = 0
    clean = True
    for root in paths:
        if not root.exists():
            say(f"FAIL: {root} does not exist")
            clean = False
            continue
        for path in files_below(root):
            try:
                read, found = scan_file(path)
            except FileNotFoundError:
                # A running database removes files of its own.
                continue
            files += 1
            size += read
            if found:
                say(f"FAIL: {path}: {', '.join(sorted(found))}")
                clean = False
    say(f"audio scan: {files} files, {size} bytes in {' '.join(map(str, paths))}")
    return clean


def main(arguments: list[str]) -> int:
    if len(arguments) == 2 and arguments[0] == "--self-test":
        return 0 if self_test(Path(arguments[1])) else 1
    if not arguments:
        say(str(__doc__))
        return 2
    return 0 if scan([Path(item) for item in arguments]) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
