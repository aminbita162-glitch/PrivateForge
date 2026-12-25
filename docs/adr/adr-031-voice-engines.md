# ADR-031: faster-whisper and Piper as the local voice engines

Status: Accepted; who reads Persian text aloud is open for the owner (OD-5)

## Context

ADR-015 allows local voice only. Phase 14 names faster-whisper for dictation and asks for an engine of
the class of Piper or Kokoro, chosen by benchmark, for reading aloud. Both run without a network
(`net_voice` is internal), as numeric users, with a read-only root and models mounted read-only.

## Speech to text

faster-whisper 1.2.1 with int8 weights on 4 CPUs (Linux arm64 container, 2026-12-25). The sentences were
spoken by Piper, so they say little about real recordings; the owner's own are measured with V-A1.

| | `small` | `large-v3-turbo` |
| --- | --- | --- |
| Word error rate, English (59 words) | 0.017 | 0.034 |
| Word error rate, Persian (62 words) | 0.645 | 0.355 |
| Real time factor, English, 21 s | 0.16 | 0.44 |
| Real time factor, Persian, 21 s | 0.26 | 0.31 |
| Peak memory (limit 4 GB) | 1.1 GB | 3.4 GB |

Piper varies tone and timing at random. With the same build the Persian word error rate of `small` moved
between 0.53 and 0.74 (mean 0.63, 30 recordings), so a single run says little and the bound of the nightly
job (0.6) failed by chance. The benchmark therefore speaks without the variation (`PF_TTS_REPEATABLE=1`, set
by `scripts/voice_eval.sh` only): the same build now always gives the same numbers (0.017 and 0.548), and the
nightly job shows a change of the engines or models. It does not say that `small` is good at Persian: with
the voice that people hear, about six of ten Persian words have an error. The repeatable benchmark gave
0.548 on arm64 and 0.661 on the amd64 runner of the nightly job: `small` does not keep the bound of 0.6.
Weights in float32 do not help (mean 0.631). `large-v3-turbo` had 0.321 on average and 0.371 at worst on the
same recordings.

The model works on windows of 30 seconds, so a recording of 3 seconds takes nearly as long as one of 25.
The number of threads follows the CPU limit of the container: with one thread per core of the host the
same work took about four times longer.

`large-v3-turbo` is the default: it is the only one of the two that keeps the bound of the nightly job for
Persian, and it fits into the limits of the service (4 GB, 4 CPUs, real time factor below 0.5). Until
2026-12-25 it was `small`. `PF_STT_MODEL=small` in `.env` selects that one, for a host with little memory or
for English only; run `scripts/fetch_models.sh --voice` after a change. V-A1 measures both on the target host.

## Text to speech

Six sentences per language, 2 CPUs and 1 GB, same host and day.

| | Piper 1.9.0 (medium voices) | Kokoro 82M v1.0 (int8, ONNX) |
| --- | --- | --- |
| Real time factor, English | 0.20 | 0.98 |
| Real time factor, Persian | 0.19 | no Persian voice |
| Median time for one sentence | 0.65 s | 2.95 s |
| Peak memory | 522 MB (two voices) | 369 MB |

Piper: it is faster and the only one of the two with Persian voices. The voices are `ljspeech`
(public domain) and `amir` (CC0). Kokoro was not measured further.

Piper and its phonemizer are GPL-3.0. They exist in the `pf-tts` image only, a program of its own that the
backend reaches over HTTP; no code of the application imports them (R-071).

## Recordings of the browsers

The browser is asked for the first container it supports: WebM with Opus, else MP4 with AAC. The server
looks at the first bytes, not at the declared type, and `scripts/net.sh voice` decodes both containers in
the image.

| Browser | Container | Checked |
| --- | --- | --- |
| Chrome, Edge, other Chromium | WebM, Opus | Chromium in the e2e suite, with the fake microphone |
| Firefox | WebM, Opus | container only |
| Safari 18.4 and later | WebM, Opus | container only |
| Safari before 18.4 | MP4, AAC | container only |

## Persian speech

`PF_PERSIAN_VOICE` decides (OD-5): `server` (Piper, the default until the owner has listened, V-A2),
`device` (a voice of the device that the browser marks as local) or `off`. The interface never uses a
voice without `localService === true`.

## Consequences

Without the profile `voice` both routes answer 503 `VOICE_UNAVAILABLE`, and reading aloud falls back to a
local voice of the device. The push pipeline uses scripted engines behind the real HTTP layer;
`scripts/voice_eval.sh` runs the real models every night.
