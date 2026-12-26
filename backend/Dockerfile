# Backend and worker images (Phase 3 D1). One code base, two final targets.
# Every stage starts from the digest-pinned python base (infra/IMAGES.lock, name "python").
# Only the stages "wheelhouse" and "packages" have a network: they download the hashed
# requirements as wheels and the Debian packages. Every other step is built from that with
# --network=none (ADD-13, tests/infra/test_build_stages.py). The runtime has no compiler; libmagic, Tesseract and the libraries of OCR
# engine 2 are Debian packages (KG-007); the build context is backend/ (.dockerignore).

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS wheelhouse
WORKDIR /build
COPY requirements.txt ./
RUN python -m pip download --no-cache-dir --disable-pip-version-check --require-hashes \
      --no-deps --only-binary=:all: --dest /wheels -r requirements.txt

# Debian packages of the later stages, one directory for each of them.
FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS packages
RUN mkdir -p /debs/files/partial /debs/backend/partial /debs/worker/partial \
 && apt-get update \
 && apt-get install -y --no-install-recommends --download-only \
      -o Dir::Cache::archives=/debs/files libmagic1t64 \
 && apt-get install -y --no-install-recommends --download-only \
      -o Dir::Cache::archives=/debs/backend age \
 && apt-get install -y --no-install-recommends --download-only \
      -o Dir::Cache::archives=/debs/worker tesseract-ocr libgl1 libglib2.0-0t64

# Language model of the redactor: URL and SHA-256 equal infra/models.lock
# (tests/infra/test_model_pins.py); it is never downloaded at run time.
FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS models
ADD --checksum=sha256:5e6329fe3fecedb1d1a02c3ea2172ee0fede6cea6e4aefb6a02d832dba78a310 \
    https://github.com/explosion/spacy-models/releases/download/en_core_web_md-3.8.0/en_core_web_md-3.8.0-py3-none-any.whl \
    /build/model.whl
RUN --network=none python -m zipfile -e /build/model.whl /build/model \
 && mkdir -p /opt/models \
 && mv /build/model/en_core_web_md/en_core_web_md-3.8.0 /opt/models/en_core_web_md

FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PATH=/opt/venv/bin:$PATH
COPY requirements.txt /tmp/requirements.txt
RUN --network=none --mount=type=bind,from=wheelhouse,source=/wheels,target=/wheels \
    /usr/local/bin/python -m venv --without-pip /opt/venv \
 && /usr/local/bin/python -m pip --python /opt/venv/bin/python install --no-index --find-links /wheels \
      --require-hashes --no-deps -r /tmp/requirements.txt \
 && rm /tmp/requirements.txt
COPY --from=models /opt/models /opt/models
WORKDIR /app

# Language data of OCR engine 1 (infra/models.lock); the Debian package has no Persian data here.
FROM python:3.12.16-slim-trixie@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS tessdata
ADD --checksum=sha256:7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2 \
    https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/eng.traineddata \
    /opt/tessdata/eng.traineddata
ADD --checksum=sha256:db1c0a91208aff00d3cf1ed2c1d23f76419afd5f024688b4f71adc3f2ce4a505 \
    https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/4.1.0/fas.traineddata \
    /opt/tessdata/fas.traineddata
RUN --network=none chmod -R a=rX /opt/tessdata

# Both services use the files volume. A new volume takes owner and mode of this directory: the
# shared group 10100 may write, and the setgid bit keeps the group on everything inside.
# The application is copied last, so a change of it does not install the packages again.
FROM runtime AS files
RUN --network=none --mount=type=bind,from=packages,source=/debs/files,target=/debs \
    apt-get install -y --no-install-recommends /debs/*.deb \
 && install -d -o 10001 -g 10100 -m 2770 /var/lib/pf/files /var/lib/pf/files/q /var/lib/pf/files/c

FROM files AS backend
# Encrypts and decrypts exports (Phase 16 D4).
RUN --network=none --mount=type=bind,from=packages,source=/debs/backend,target=/debs \
    apt-get install -y --no-install-recommends /debs/*.deb
COPY app ./app
# pfctl migrate runs from this image.
COPY alembic.ini ./
COPY alembic ./alembic
USER 10001:10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "app", "--host", "0.0.0.0", "--port", "8000"]

FROM files AS worker
RUN --network=none --mount=type=bind,from=packages,source=/debs/worker,target=/debs \
    apt-get install -y --no-install-recommends /debs/*.deb
COPY --from=tessdata /opt/tessdata /opt/tessdata
COPY app ./app
# onnxruntime carries a telemetry client: switched off here and in the sandbox (R-014).
ENV TESSDATA_PREFIX=/opt/tessdata ORT_DISABLE_TELEMETRY=1
USER 10002:10002
ENTRYPOINT ["python", "-m", "app.workers.main"]
