# Backend and worker images (Phase 3 D1). One code base, two final targets.
# Every stage starts from the digest-pinned python base (infra/IMAGES.lock, name "python").
# Stage "wheelhouse" downloads the hashed runtime requirements as wheels only (network
# at build time); the runtime stage installs them offline (--no-index, --require-hashes,
# --no-deps). The runtime has no compiler; the build context is backend/ (.dockerignore).

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS wheelhouse
WORKDIR /build
COPY requirements.txt ./
RUN python -m pip download --no-cache-dir --disable-pip-version-check --require-hashes \
      --no-deps --only-binary=:all: --dest /wheels -r requirements.txt

# Language model of the redactor: URL and SHA-256 equal infra/models.lock
# (tests/infra/test_model_pins.py); it is never downloaded at run time.
FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS models
ADD --checksum=sha256:5e6329fe3fecedb1d1a02c3ea2172ee0fede6cea6e4aefb6a02d832dba78a310 \
    https://github.com/explosion/spacy-models/releases/download/en_core_web_md-3.8.0/en_core_web_md-3.8.0-py3-none-any.whl \
    /build/model.whl
RUN python -m zipfile -e /build/model.whl /build/model \
 && mkdir -p /opt/models \
 && mv /build/model/en_core_web_md/en_core_web_md-3.8.0 /opt/models/en_core_web_md

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
RUN --mount=type=bind,from=wheelhouse,source=/wheels,target=/wheels \
    /usr/local/bin/python -m venv --without-pip /opt/venv \
 && /usr/local/bin/python -m pip --python /opt/venv/bin/python install --no-index --find-links /wheels \
      --require-hashes --no-deps -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt
COPY --from=models /opt/models /opt/models
WORKDIR /app
COPY app ./app

FROM runtime AS backend
# pfctl migrate runs from this image.
COPY alembic.ini ./
COPY alembic ./alembic
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "app", "--host", "0.0.0.0", "--port", "8000"]

FROM runtime AS worker
USER 10002:10002
ENTRYPOINT ["python", "-m", "app.workers.main"]
