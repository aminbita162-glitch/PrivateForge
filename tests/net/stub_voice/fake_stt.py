"""The speech to text service with a scripted engine: the real HTTP layer, no model.

Every recording gives the same words with a synthetic key in them, so a test can prove that
the key never reaches the browser. The glossary is repeated, which proves that it arrived.
"""

from __future__ import annotations

import os

from stt_server import PORT, Job, Transcript, create_server

WORDS = "Dictated words with the key"


def spoken_secret() -> str:
    """Valid format, invalid value; put together here so that no scanner finds it in the source."""
    return "ghp_" + "a1B2" * 9


class FakeEngine:
    def transcribe(self, job: Job) -> Transcript:
        text = f"{WORDS} {spoken_secret()} end."
        if job.prompt is not None:
            text += f" Prompt: {job.prompt}"
        return Transcript(text, job.language or "en", 1.0)


def main() -> None:
    create_server(FakeEngine(), (os.environ["PF_VOICE_HOST"], PORT)).serve_forever()


if __name__ == "__main__":
    main()
