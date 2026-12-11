# Built with the repository's root as its context (docker-compose.yml says so), so every
# COPY path below starts there, and the root's .dockerignore decides what the build may see.
#
# python:3.13-slim, pinned by digest (resolved 2026-11-20). The monthly rebuild
# bumps this line deliberately; it never floats.
ARG PYTHON_IMAGE=python:3.13-slim@sha256:e48f59cdba69a3cbd9ed2cf0f348d90d45a8d350d98134cf1070bc106ee9ed90

# --- build stage: compilers live here and are thrown away --------------------
FROM ${PYTHON_IMAGE} AS build
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc pkg-config libmariadb-dev \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.txt

# --- runtime -----------------------------------------------------------------
FROM ${PYTHON_IMAGE}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends libmariadb3 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin argonauth \
    && mkdir -p /srv/static /srv/run && chown argonauth /srv/static /srv/run
COPY --from=build /install /usr/local
COPY app/ /srv/app/
COPY docker/entrypoint.sh /srv/entrypoint.sh
# Compile once at build time: the root filesystem is read-only at run time
RUN python -m compileall -q /srv/app
USER argonauth
WORKDIR /srv/app
EXPOSE 8000
ENTRYPOINT ["/bin/sh", "/srv/entrypoint.sh"]
