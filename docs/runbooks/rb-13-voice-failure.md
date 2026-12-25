# RB-13: STT/TTS failure

Use this when dictation or reading aloud does not work. Nothing else depends on the two services;
chats, files and search go on without them.

## 1. Start the voice profile

```
scripts/fetch_models.sh --voice
docker compose --profile voice build stt tts
docker compose --profile voice up --detach --wait stt tts
```

The first command needs the network once (1.7 GB; 610 MB with `PF_STT_MODEL=small`); the services themselves never have one. After a
change of `PF_STT_MODEL` in `.env`, run all three again.

## 2. What the user sees

| Code | Meaning | Action |
| --- | --- | --- |
| `VOICE_UNAVAILABLE` | The service is not running, not reachable or answered with an error | Section 3 |
| `VOICE_BUSY` | One recording is processed at a time, two messages are read at a time | Try again |
| `VOICE_TOO_SLOW` | The recording took more than 5 minutes | Shorter recording, `PF_STT_MODEL=small`, or more CPUs |
| `AUDIO_TYPE_REJECTED`, `AUDIO_UNREADABLE` | No WebM or MP4, or a broken recording | Another browser (ADR-031) |
| `AUDIO_TOO_LONG`, `PAYLOAD_TOO_LARGE` | More than 10 minutes or 25 MB | Shorter recording |
| `RATE_LIMITED` | More than 10 recordings in a minute | Wait |
| `MIC_DENIED` | The browser or the system blocks the microphone | Allow it for this site; the page needs HTTPS |
| `VOICE_LANGUAGE_OFF`, `VOICE_NOT_ON_DEVICE` | No local voice for this text | Section 4 |

## 3. Find the cause

1. `docker compose --profile voice ps stt tts`: both must be healthy.
2. `docker compose --profile voice logs stt tts`. The logs hold the type of an error only, never words.
   `the model is missing` and `a voice is missing`: run section 1.
3. Restarts without a message: the memory limit (stt 4 GB, tts 1 GB).
   `docker inspect --format '{{.State.OOMKilled}}' <container>` shows it.
4. `scripts/voice_eval.sh` runs both services with the real models outside of the stack. PASS there means
   that the images and models are fine and the cause is in the stack.
5. `docker compose --profile core restart backend` only when `PF_STT_URL` or `PF_TTS_URL` was changed.

Never solve a failure with a cloud service or with the speech recognition of the browser (ADR-015).

## 4. Persian speech is bad

Set `PF_PERSIAN_VOICE` in `.env` and run `scripts/up.sh`:

- `server`: the local service reads it (default)
- `device`: a voice of the device that works without a network, if there is one
- `off`: Persian text is not read

## 5. Afterwards

`tests/net/egress_test.sh --require-voice` proves that the services have no way out.
`scripts/audio_scan.sh` proves that no sound was stored.
