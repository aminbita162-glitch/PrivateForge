# Voice services (Phase 14 D1): targets "stt" and "tts". Every stage starts from the digest-pinned
# python base (infra/IMAGES.lock). Hashed wheels only; models are never part of an image: they are
# mounted read-only and come from scripts/fetch_models.sh --voice (R-073).
# The services have no package in common with the backend image, so the GPL parts (Piper,
# espeak-ng, FFmpeg) stay inside of these containers (R-071).

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH \
    HF_HUB_OFFLINE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 \
    ORT_DISABLE_TELEMETRY=1 \
    PF_VOICE_HOST=0.0.0.0
RUN /usr/local/bin/python -m venv --without-pip /opt/venv
WORKDIR /voice

FROM base AS stt
COPY requirements-stt.txt /tmp/requirements.txt
RUN /usr/local/bin/python -m pip --python /opt/venv/bin/python install --require-hashes --no-deps \
      --only-binary=:all: -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt
COPY voice_http.py stt_server.py stt_engine.py ./
USER 10004:10004
ENTRYPOINT ["python", "/voice/stt_server.py"]

FROM base AS tts
COPY requirements-tts.txt /tmp/requirements.txt
RUN /usr/local/bin/python -m pip --python /opt/venv/bin/python install --require-hashes --no-deps \
      --only-binary=:all: -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt
COPY voice_http.py tts_server.py tts_engine.py ./
USER 10005:10005
ENTRYPOINT ["python", "/voice/tts_server.py"]
