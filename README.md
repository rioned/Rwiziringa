# Rwiziringa

Rwiziringa is an all-in-one Android automation workspace that combines the Mobilerun AI automation CLI, the Mobilerun Portal Android application, a FastAPI web control panel, reusable automation scripts, and Docker deployment tooling.

Use it only with Android devices you own or are explicitly authorized to manage.

## Components

| Component | Purpose |
|---|---|
| `mobilerun/` | Upstream Python AI-agent framework and command-line interface. |
| `mobilerun-portal/` | Upstream Android portal application used for device interaction. |
| `portal-webapp/` | FastAPI backend and browser UI for multi-device management, live status, commands, and logs. |
| `scripts/` | Reusable device automation and batch-operation scripts. |
| `Dockerfile` | Builds the integrated Python, web, ADB, and Android-portal runtime. |
| `docker-compose.yml` | Runs the stack with host networking and mounted provider credentials. |

The two upstream projects are recorded as Git submodules so their history and exact revisions remain reproducible.

## Clone

```bash
git clone --recurse-submodules git@github.com:rioned/Rwiziringa.git
cd Rwiziringa
```

If the repository was cloned without submodules:

```bash
git submodule update --init --recursive
```

## Run with Docker

Build and start the web portal:

```bash
docker compose up -d --build
```

Open:

```text
http://localhost:3080
```

Provider configuration and OAuth credentials are mounted from the host at runtime:

```text
~/.config/droidrun/
```

Credentials are intentionally excluded from the repository and Docker image.

## Run the CLI

```bash
docker compose run --rm mobilerun mobilerun devices
docker compose run --rm mobilerun mobilerun doctor
docker compose run --rm mobilerun mobilerun run "open settings" -d emulator-5554
```

## Local web portal

```bash
cd portal-webapp
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
./start.sh 3080
```

## Device connectivity

- Wireless devices: connect with ADB using the device's authorized `host:port` endpoint.
- Emulators: ensure the emulator is visible to `adb devices`.
- USB devices: enable USB debugging and explicitly authorize the host computer.
- Docker: host networking is enabled by default so the container can reach LAN devices and expose the UI on port 3080.

## Security

- Never commit provider credentials, OAuth sessions, device tokens, or local configuration.
- Restrict the web portal to trusted networks or place it behind authenticated TLS termination.
- Review commands before broadcasting them to multiple devices.
- Treat screenshots, logs, and device metadata as sensitive information.
- Use the automation and social-platform scripts only where you have authorization and where platform rules permit them.

## Additional documentation

See `DOCKER.md` for detailed image architecture, connectivity options, entrypoint commands, and troubleshooting notes.
