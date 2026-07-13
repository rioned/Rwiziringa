# Mobilerun — all-in-one Docker image

A single image bundling the entire `/home/lab/droidrun` stack:

| Component | Role | In the image |
|-----------|------|--------------|
| **mobilerun** | Python LLM-agent CLI/framework (all LLM providers, incl. `anthropic`) | installed into `mobilerun/.venv`, exposed as `mobilerun` |
| **portal-webapp** | FastAPI backend + SPA — the web UI (multi-device, live screen, run/broadcast) | installed into `portal-webapp/.venv`, served on **:3080** |
| **mobilerun-portal** | On-device accessibility-service **APK** | prebuilt `com.mobilerun.portal-*.apk` bundled (adb-installable) |
| **adb** | Device discovery + control | `android-tools-adb` |

The image mirrors the host path layout (`/home/lab/droidrun/...`) so the
portal backend's hard-coded CLI path resolves without any code changes — the
200 MB PyInstaller binary is replaced by a symlink to the venv console script.

## Build

```bash
cd /home/lab/droidrun
docker build -t mobilerun-allinone .
# or
docker compose build
```

## Run the web UI

```bash
docker compose up -d          # → http://localhost:3080
# equivalently:
docker run -d --name mobilerun --network host \
  -v "$HOME/.config/droidrun:/root/.config/droidrun" \
  mobilerun-allinone
```

Open <http://localhost:3080>, switch to **Grid** view, and a command runs on
all connected devices at once.

### LLM config & credentials

Config and OAuth credentials are read from `~/.config/droidrun` and mounted at
runtime — **never baked into the image**. Ensure the host has:

- `~/.config/droidrun/config.yaml` — LLM profiles (provider/model)
- `~/.config/droidrun/credentials` — e.g. anthropic_oauth creds

If you don't have them yet, generate inside the container:

```bash
docker compose run --rm mobilerun mobilerun configure --provider anthropic_oauth
```

## Run the CLI directly

```bash
docker compose run --rm mobilerun mobilerun devices
docker compose run --rm mobilerun mobilerun run "open settings" -d emulator-5554
docker run --rm -it --network host \
  -v "$HOME/.config/droidrun:/root/.config/droidrun" \
  mobilerun-allinone mobilerun doctor
```

## Connecting devices

- **Wireless / LAN phones** — set `ADB_CONNECT` (comma/space separated `ip:port`)
  to auto-attach on boot, or `docker compose exec mobilerun adb connect <ip:port>`.
- **Emulator / host adb** — use `--network host` (default in compose) so the
  container shares the LAN; or publish `3080:3080` and point
  `ADB_SERVER_SOCKET=tcp:host.docker.internal:5037` at a host-side adb server
  (see the commented block in `docker-compose.yml`).
- **USB devices** — add `--device /dev/bus/usb` (and usually `--privileged`),
  or uncomment the USB lines in `docker-compose.yml`.

> **adb server conflict:** with host networking the container starts its own
> adb server on `:5037`. If the host also runs one, stop it (`adb kill-server`)
> or use the bridge + `ADB_SERVER_SOCKET` option instead.

## Install the on-device Portal APK

```bash
docker compose exec mobilerun bash -c \
  'adb -s <serial> install -r \
   /home/lab/droidrun/mobilerun-portal/app/build/outputs/apk/debug/com.mobilerun.portal-*.apk'
```

## Entrypoint commands

| Command | Action |
|---------|--------|
| `portal` (default) | run portal-webapp on `$PORT` (3080) |
| `mobilerun <args>` | run the mobilerun CLI |
| `shell` / `bash` | interactive shell |
| anything else | exec'd verbatim |

## Notes

- **Android app builds are not performed in the image** — the app is Kotlin/Gradle
  and would require the full Android SDK. The prebuilt debug APK is bundled; to
  rebuild it, use the Gradle toolchain in `mobilerun-portal/` on a host with the SDK.
- Do **not** pass `--stream` / enable `agent.streaming` with the `anthropic_oauth`
  provider — it raises `NotImplementedError`. The portal already avoids this.
