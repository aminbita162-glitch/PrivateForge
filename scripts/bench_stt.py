"""Benchmark of dictation and read-aloud (Phase 14 D5): word error rate and real time factor.

Standard library only; it talks HTTP to running voice services and stores nothing. Run it
through scripts/voice_eval.sh, which starts the services without a network:

  synthetic  sentences are spoken by the speech service and written down by the recognizer.
             That proves the way through both services; clean synthetic speech says little
             about real recordings.
  --owner    [M] own recordings: NAME.webm, .mp4, .m4a or .wav with the spoken words in
             NAME.txt. Persian when NAME starts with "fa", else recognized automatically.
             Numbers only are printed, never a word or a file name.
  --listen   [M] writes the Persian sentences as WAV files and a form for the ratings.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
import sys
import time
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from http import HTTPStatus
from http.client import HTTPConnection
from pathlib import Path
from typing import Final

TIMEOUT_S: Final = 600.0
WAV_HEADER: Final = 44
SUFFIXES: Final = (".webm", ".mp4", ".m4a", ".wav")
#: Highest accepted real time factor on the target hardware (Phase 14 D5).
TARGET_RTF: Final = 0.5
ENGLISH: Final = (
    "This is a short test of the quality of the voice.",
    "Please check the backup before eight in the evening.",
    "The weather is sunny today and we are going to the mountains.",
    "This program keeps everything on the same server.",
    "The meeting with the technical team starts tomorrow at ten.",
    "Read the guide carefully before you install the program.",
)
PERSIAN: Final = (
    (
        "\u0633\u0644\u0627\u0645\u060c \u0627\u06cc\u0646 \u06cc\u06a9 "
        "\u0622\u0632\u0645\u0627\u06cc\u0634 \u06a9\u0648\u062a\u0627\u0647 "
        "\u0628\u0631\u0627\u06cc \u0633\u0646\u062c\u0634 \u06a9\u06cc\u0641\u06cc\u062a "
        "\u0635\u062f\u0627 \u0627\u0633\u062a."
    ),
    (
        "\u0644\u0637\u0641\u0627 \u0641\u0627\u06cc\u0644 "
        "\u067e\u0634\u062a\u06cc\u0628\u0627\u0646 \u0631\u0627 \u067e\u06cc\u0634 "
        "\u0627\u0632 \u0633\u0627\u0639\u062a \u0647\u0634\u062a \u0634\u0628 "
        "\u0628\u0631\u0631\u0633\u06cc \u06a9\u0646."
    ),
    (
        "\u0647\u0648\u0627 \u0627\u0645\u0631\u0648\u0632 "
        "\u0622\u0641\u062a\u0627\u0628\u06cc \u0627\u0633\u062a \u0648 \u0645\u0627 "
        "\u0628\u0647 \u06a9\u0648\u0647 \u0645\u06cc\u200c\u0631\u0648\u06cc\u0645."
    ),
    (
        "\u0627\u06cc\u0646 \u0628\u0631\u0646\u0627\u0645\u0647 \u0647\u0645\u0647 "
        "\u0686\u06cc\u0632 \u0631\u0627 \u0631\u0648\u06cc \u0647\u0645\u06cc\u0646 "
        "\u0633\u0631\u0648\u0631 \u0646\u06af\u0647 "
        "\u0645\u06cc\u200c\u062f\u0627\u0631\u062f."
    ),
    (
        "\u0641\u0631\u062f\u0627 \u062c\u0644\u0633\u0647 \u0628\u0627 \u062a\u06cc\u0645 "
        "\u0641\u0646\u06cc \u0633\u0627\u0639\u062a \u062f\u0647 \u0635\u0628\u062d "
        "\u0628\u0631\u06af\u0632\u0627\u0631 \u0645\u06cc\u200c\u0634\u0648\u062f."
    ),
    (
        "\u0628\u0631\u0627\u06cc \u0646\u0635\u0628 \u0628\u0631\u0646\u0627\u0645\u0647 "
        "\u0627\u0628\u062a\u062f\u0627 \u0631\u0627\u0647\u0646\u0645\u0627 \u0631\u0627 "
        "\u0628\u0627 \u062f\u0642\u062a \u0628\u062e\u0648\u0627\u0646\u06cc\u062f."
    ),
)
#: Arabic letters that Persian keyboards and models use for the same sound.
_LETTERS: Final = str.maketrans({"\u064a": "\u06cc", "\u0643": "\u06a9", "\u200c": " "})
_RATING: Final = """# Persian voice: rating by the owner

Listen to every file. 1 = not understandable, 3 = clear but artificial, 5 = natural.
With an average below 3, set PF_PERSIAN_VOICE to device or off (RB-13 section 4).

| File | Understandable (1-5) | Pleasant (1-5) | Wrong words |
|---|---|---|---|
"""


@dataclass(frozen=True)
class Sample:
    audio: bytes
    language: str
    words: str


@dataclass(frozen=True)
class Result:
    language: str
    errors: int
    words: int
    audio_s: float
    took_s: float


def normal(text: str) -> list[str]:
    """Words without case, marks and spelling variants of the same letter."""
    folded = unicodedata.normalize("NFKC", text).translate(_LETTERS).casefold()
    letters = "".join(char for char in folded if not unicodedata.combining(char))
    return re.findall(r"[^\W_]+", letters)


def word_errors(expected: Sequence[str], heard: Sequence[str]) -> int:
    """Smallest number of changed, missing and additional words."""
    row = list(range(len(heard) + 1))
    for index, word in enumerate(expected, 1):
        before, row[0] = row[0], index
        for place, other in enumerate(heard, 1):
            change = before + (word != other)
            before = row[place]
            row[place] = min(change, before + 1, row[place - 1] + 1)
    return row[-1]


def post(address: str, path: str, body: bytes, headers: dict[str, str]) -> bytes:
    connection = HTTPConnection(address, timeout=TIMEOUT_S)
    try:
        connection.request("POST", path, body, headers)
        reply = connection.getresponse()
        data = reply.read()
        if reply.status != HTTPStatus.OK:
            # The body is a constant code of the service (voice_http.RefusalError).
            msg = f"{path} answered {reply.status}: {data[:80].decode('ascii', 'replace')}"
            raise SystemExit(msg)
        return data
    finally:
        connection.close()


def speak(address: str, texts: Sequence[str], language: str) -> bytes:
    segments = [{"text": text, "language": language} for text in texts]
    body = json.dumps({"segments": segments}).encode()
    return post(address, "/synthesize", body, {"Content-Type": "application/json"})


def wav_seconds(audio: bytes) -> float:
    return (len(audio) - WAV_HEADER) / 2 / int.from_bytes(audio[24:28], "little")


def listen_to(address: str, sample: Sample, prompt: str) -> Result:
    headers = {"X-Language": "fa" if sample.language == "fa" else "auto"}
    if prompt:
        headers["X-Prompt"] = base64.b64encode(prompt.encode()).decode()
    started = time.perf_counter()
    reply = json.loads(post(address, "/transcribe", sample.audio, headers))
    took = time.perf_counter() - started
    expected = normal(sample.words)
    errors = word_errors(expected, normal(reply["text"]))
    return Result(sample.language, errors, len(expected), float(reply["duration_s"]), took)


def synthetic(tts: str) -> Iterator[Sample]:
    """One recording per language: the recognizer always works on windows of 30 seconds, so
    the time for single sentences would say nothing about a dictation."""
    for language, sentences in (("en", ENGLISH), ("fa", PERSIAN)):
        started = time.perf_counter()
        audio = speak(tts, sentences, language)
        took_s, audio_s = time.perf_counter() - started, wav_seconds(audio)
        say({"speech": language, "audio_s": audio_s, "rtf": took_s / audio_s})
        yield Sample(audio, language, " ".join(sentences))


def recordings(directory: Path) -> Iterator[Sample]:
    for path in sorted(directory.iterdir()):
        words = path.with_suffix(".txt")
        if path.suffix.lower() in SUFFIXES and words.is_file():
            language = "fa" if path.name.lower().startswith("fa") else "auto"
            yield Sample(path.read_bytes(), language, words.read_text(encoding="utf-8"))


def say(values: dict[str, object]) -> None:
    rounded = {k: round(v, 3) if isinstance(v, float) else v for k, v in values.items()}
    sys.stdout.write(json.dumps(rounded) + "\n")
    sys.stdout.flush()


def write_listening_test(tts: str, directory: Path) -> None:
    form = _RATING
    for number, text in enumerate(PERSIAN, 1):
        name = f"fa-{number}.wav"
        (directory / name).write_bytes(speak(tts, [text], "fa"))
        form += f"| {name} | | | |\n"
    (directory / "rating.md").write_text(form, encoding="utf-8")
    sys.stdout.write(f"wrote {len(PERSIAN)} files and rating.md\n")


def report(results: Sequence[Result], max_wer: float, max_rtf: float) -> bool:
    """One line per language and one for all; whether both limits are kept."""
    passed = bool(results)
    for language in (*sorted({item.language for item in results}), "all"):
        chosen = [item for item in results if language in (item.language, "all")]
        words, audio_s = sum(r.words for r in chosen), sum(r.audio_s for r in chosen)
        if not words or not audio_s:
            return False
        wer = sum(r.errors for r in chosen) / words
        rtf = sum(r.took_s for r in chosen) / audio_s
        say(
            {
                "recognition": language,
                "samples": len(chosen),
                "words": words,
                "audio_s": audio_s,
                "wer": wer,
                "rtf": rtf,
            }
        )
        passed = passed and wer <= max_wer and rtf <= max_rtf
    return passed


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Word error rate and real time factor.")
    parser.add_argument("--stt", default="127.0.0.1:9000")
    parser.add_argument("--tts", default="127.0.0.1:9001")
    parser.add_argument("--owner", type=Path)
    parser.add_argument("--listen", type=Path)
    parser.add_argument("--prompt", default="", help="technical terms, as in the glossary")
    parser.add_argument("--max-wer", type=float, default=1.0)
    parser.add_argument("--max-rtf", type=float, default=TARGET_RTF)
    options = parser.parse_args(argv)
    if options.listen is not None:
        write_listening_test(options.tts, options.listen)
        return 0
    samples = synthetic(options.tts) if options.owner is None else recordings(options.owner)
    results = [listen_to(options.stt, sample, options.prompt) for sample in samples]
    passed = report(results, options.max_wer, options.max_rtf)
    limits = f"word error rate <= {options.max_wer}, real time factor <= {options.max_rtf}"
    sys.stdout.write(f"bench_stt: {'PASS' if passed else 'FAIL'} ({limits})\n")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
