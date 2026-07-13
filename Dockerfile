# syntax=docker/dockerfile:1
###############################################################################
# Mobilerun — all-in-one image
#
# Bundles the whole /home/lab/droidrun stack in a single container:
#   • mobilerun         — Python LLM-agent CLI/framework (+ all LLM providers)
#   • portal-webapp     — FastAPI backend + SPA (the web UI, served on :3080)
#   • mobilerun-portal  — prebuilt on-device Portal APK (adb-installable)
#   • adb + toolchain   — device discovery / control
#
# The image mirrors the host path layout (/home/lab/droidrun/...) so the
# portal-webapp backend's hard-coded CLI path resolves with no code changes.
###############################################################################
FROM python:3.13-slim AS base

# uv — fast, deterministic Python installer (copied from its official image)
COPY --from=ghcr.io/astral-sh/uv:0.5.11 /uv /uvx /usr/local/bin/

ENV DEBIAN_FRONTEND=noninteractive \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_NO_CACHE=1

# System dependencies:
#   android-tools-adb  device discovery + control (adb)
#   build-essential    wheel-compile fallback for deps without cp313 wheels
#   tini               proper PID-1 signal handling / zombie reaping
#   curl/git/certs     misc runtime + install support
RUN apt-get update && apt-get install -y --no-install-recommends \
        android-tools-adb \
        build-essential \
        ca-certificates \
        curl \
        git \
        tini \
    && rm -rf /var/lib/apt/lists/*

# Mirror the host layout so portal-webapp's MOBILERUN_CLI
# (/home/lab/droidrun/mobilerun/dist/mobilerun) resolves unchanged.
ENV APP_ROOT=/home/lab/droidrun
WORKDIR ${APP_ROOT}

# ── 1. mobilerun framework + CLI (own venv, mirrors the host) ─────────────
# The [anthropic] extra is required: the portal drives the anthropic_oauth
# provider (claude-opus-4-8), and anthropic is NOT in the base dependencies.
COPY mobilerun/ ${APP_ROOT}/mobilerun/
RUN uv venv ${APP_ROOT}/mobilerun/.venv \
    && VIRTUAL_ENV=${APP_ROOT}/mobilerun/.venv \
       uv pip install --no-cache "${APP_ROOT}/mobilerun[anthropic]" \
    # portal-webapp shells out to mobilerun/dist/mobilerun — point that path at
    # the freshly installed console script (not the 200 MB PyInstaller binary).
    && mkdir -p ${APP_ROOT}/mobilerun/dist \
    && ln -sf ${APP_ROOT}/mobilerun/.venv/bin/mobilerun \
              ${APP_ROOT}/mobilerun/dist/mobilerun

# ── 2. portal-webapp backend (own venv) ───────────────────────────────────
# requirements first for layer caching, then the app source.
COPY portal-webapp/requirements.txt ${APP_ROOT}/portal-webapp/requirements.txt
RUN uv venv ${APP_ROOT}/portal-webapp/.venv \
    && VIRTUAL_ENV=${APP_ROOT}/portal-webapp/.venv \
       uv pip install --no-cache -r ${APP_ROOT}/portal-webapp/requirements.txt
COPY portal-webapp/ ${APP_ROOT}/portal-webapp/

# ── 3. on-device Portal APK + helper scripts ──────────────────────────────
COPY mobilerun-portal/ ${APP_ROOT}/mobilerun-portal/
COPY scripts/ ${APP_ROOT}/scripts/

# ── runtime ────────────────────────────────────────────────────────────────
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod +x /usr/local/bin/docker-entrypoint.sh

# LLM config + OAuth credentials live under ~/.config/droidrun — mount your
# host copy at runtime; never bake secrets into an image layer.
ENV HOME=/root \
    PORT=3080
VOLUME ["/root/.config/droidrun"]

EXPOSE 3080

# Simple liveness check against the device-list API.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://localhost:${PORT}/api/devices" >/dev/null || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]
CMD ["portal"]
