#!/usr/bin/env bash
# Entrypoint for the all-in-one Mobilerun image.
#
#   portal            (default) run the portal-webapp web UI on $PORT
#   mobilerun <args>  run the mobilerun CLI (e.g. `mobilerun devices`)
#   shell | bash      drop into an interactive shell
#   <anything else>   exec'd verbatim
set -euo pipefail

APP_ROOT=/home/lab/droidrun

# Optionally attach remote/wireless ADB devices at boot.
# ADB_CONNECT accepts a comma/space separated list of ip:port targets, e.g.
#   ADB_CONNECT="192.168.0.120:43761,192.168.0.121:5555"
if [[ -n "${ADB_CONNECT:-}" ]]; then
  adb start-server >/dev/null 2>&1 || true
  for target in ${ADB_CONNECT//,/ }; do
    echo "[entrypoint] adb connect ${target}"
    adb connect "${target}" || true
  done
fi

cmd="${1:-portal}"
case "${cmd}" in
  portal)
    echo "[entrypoint] starting portal-webapp on 0.0.0.0:${PORT:-3080}"
    cd "${APP_ROOT}/portal-webapp/backend"
    exec "${APP_ROOT}/portal-webapp/.venv/bin/uvicorn" main:app \
      --host 0.0.0.0 --port "${PORT:-3080}" --log-level "${LOG_LEVEL:-info}"
    ;;
  mobilerun)
    shift
    exec "${APP_ROOT}/mobilerun/.venv/bin/mobilerun" "$@"
    ;;
  shell|bash)
    exec /bin/bash
    ;;
  *)
    exec "$@"
    ;;
esac
