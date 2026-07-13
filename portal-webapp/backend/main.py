"""
Portal WebApp — FastAPI backend for remote Android device management.

Proxies the Mobilerun Portal REST API + WebSocket event stream to a
professional single-page frontend. Supports multi-device, auto-ADB-discovery,
auto-port-forwarding, and live screen streaming.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import os
import re
import shutil
import time
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
import yaml
from async_adbutils import adb as adb_lib
from PIL import Image
from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from mobilerun_core_local.driver.android.portal import (
    PORTAL_PACKAGE_NAME,
    portal_content_uri,
)
from mobilerun_core_local.transport.android.portal_client import PortalClient
from pydantic import BaseModel

# ── Logging ──────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("portal-webapp")

# ── Structured log ring-buffer ────────────────────────────────────────────
# Each entry: {ts, level, category, serial, message}
LOG_CATEGORIES = {"adb", "connect", "portal", "tcp", "screenshot", "health", "reconnect", "mobilerun", "system", "action", "config"}
_log_buffer: List[dict] = []
_LOG_MAX = 2000


def log_event(level: str, category: str, message: str, serial: str = ""):
    """Write to both Python logger and the in-memory ring buffer.

    ``category`` must be one of LOG_CATEGORIES.
    ``level`` is one of DEBUG, INFO, WARNING, ERROR.
    """
    assert category in LOG_CATEGORIES, f"Unknown log category: {category}"
    entry = {
        "ts": time.time(),
        "level": level.upper(),
        "category": category,
        "serial": serial,
        "message": message,
    }
    _log_buffer.append(entry)
    if len(_log_buffer) > _LOG_MAX:
        _log_buffer[:200] = []  # drop oldest 200

    # Also send to Python logger
    log_fn = getattr(logger, level.lower(), logger.info)
    if serial:
        log_fn("[%s] [%s] %s", category, serial, message)
    else:
        log_fn("[%s] %s", category, message)

# ── Mobilerun CLI path ───────────────────────────────────────────────────
MOBILERUN_CLI = Path("/home/lab/droidrun/mobilerun/dist/mobilerun")
CONFIG_PATH = Path(os.path.expanduser("~/.config/droidrun/config.yaml"))


# ── Config helpers ──────────────────────────────────────────────────────────


def _load_config() -> dict:
    """Read the mobilerun config YAML file."""
    if not CONFIG_PATH.exists():
        return {}
    with open(CONFIG_PATH) as f:
        return yaml.safe_load(f) or {}


def _save_config(data: dict):
    """Write the mobilerun config YAML file (full overwrite)."""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_PATH, "w") as f:
        yaml.dump(data, f, default_flow_style=False, allow_unicode=True)


# ── Device registry ──────────────────────────────────────────────────────
_devices: Dict[str, PortalClient] = {}
# serial -> asyncio.Task (background event poller)
_event_tasks: Dict[str, asyncio.Task] = {}
# serial -> set[asyncio.Queue] (SSE subscriber queues)
_event_queues: Dict[str, set[asyncio.Queue]] = {}
STATIC_DIR = Path(__file__).resolve().parent / "static"

# ── Live frame streaming ──────────────────────────────────────────────────
# One background capture loop per device feeds a cached JPEG frame that every
# viewer (single view, grid tiles, multiple browsers) shares. This decouples
# device load from viewer count and lets us push frames over a single MJPEG
# connection instead of each client polling with cache-busting GETs.
ADB_BIN = shutil.which("adb") or "/home/lab/Android/Sdk/platform-tools/adb"
STREAM_WIDTH = 540        # downscale target width for the live preview
STREAM_JPEG_QUALITY = 70  # JPEG quality — small, consistent frames

_frame_cache: Dict[str, bytes] = {}            # serial -> latest JPEG bytes
_frame_version: Dict[str, int] = {}            # serial -> monotonically-increasing frame id
_frame_conds: Dict[str, asyncio.Condition] = {}  # serial -> "new frame / device gone" signal
_stream_viewers: Dict[str, int] = {}           # serial -> active MJPEG viewer count
_capture_tasks: Dict[str, asyncio.Task] = {}   # serial -> capture loop task


# ── Helpers ──────────────────────────────────────────────────────────────


def _serialize_state(raw: dict) -> dict:
    """Normalise the Portal state dict so the frontend gets a clean shape."""
    # Unwrap known nested wrappers
    for key in ("result", "data"):
        val = raw.get(key)
        if isinstance(val, dict):
            raw = val
            break
        if isinstance(val, str):
            try:
                raw = json.loads(val)
            except json.JSONDecodeError:
                pass
            break

    ctx = raw.get("device_context") or {}
    tree = raw.get("a11y_tree") or {}
    phone = raw.get("phone_state") or {}

    # The Portal /state payload has no device_context of its own, so the screen
    # size and foreground app must be recovered from the data that *is* present:
    # the a11y tree's root bounds and phone_state.packageName. Falling back to
    # device_context keeps us compatible with any Portal build that does send it.
    screen = ctx.get("screen_bounds") or {}
    width = screen.get("width", 0) or screen.get("right", 0)
    height = screen.get("height", 0) or screen.get("bottom", 0)
    if not (width and height):
        width, height = _screen_from_tree(tree)

    current_app = ctx.get("current_app", "") or phone.get("packageName", "") or ""

    return {
        "a11y_tree": tree,
        "phone_state": phone,
        "device_context": {
            "screen_bounds": {"width": width, "height": height},
            "current_app": current_app,
            "battery": ctx.get("battery", 0) or 0,
        },
    }


def _screen_from_tree(tree) -> tuple[int, int]:
    """Recover the display size from the a11y tree's root bounds.

    Portal reports each node's bounds as an ``"left, top, right, bottom"``
    string; the outermost node spans the whole screen, so its right/bottom give
    the display size. Returns ``(0, 0)`` when the tree is empty or unparseable.
    """
    roots = tree if isinstance(tree, list) else [tree] if isinstance(tree, dict) else []
    w = h = 0
    for node in roots:
        if not isinstance(node, dict):
            continue
        b = node.get("bounds")
        if not isinstance(b, str):
            continue
        try:
            l, t, r, bot = (int(x.strip()) for x in b.split(","))
        except (ValueError, TypeError):
            continue
        w = max(w, r)
        h = max(h, bot)
    return w, h


async def _run_adb(*args: str, timeout: float = 10.0) -> str:
    """Run the adb CLI and return combined stdout/stderr as text."""
    proc = await asyncio.create_subprocess_exec(
        ADB_BIN, *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    return out.decode(errors="replace")


async def _adb_autoconnect() -> None:
    """Discover paired wireless devices via mDNS and (re)connect any missing.

    Android's wireless-debugging port rotates on every reconnect, so a fixed
    ``ip:port`` serial goes stale. The mDNS service name
    (``adb-…._adb-tls-connect._tcp``) is stable across port changes — connecting
    by that name keeps a device attached under a constant serial even as its
    port moves. Running this on a timer makes wireless connections self-heal.
    """
    try:
        services = await _run_adb("mdns", "services", timeout=6)
        listing = await _run_adb("devices", timeout=6)
    except Exception:
        return

    connected = {
        line.split("\t")[0]
        for line in listing.splitlines()[1:]
        if "\tdevice" in line
    }

    for line in services.splitlines():
        if "_adb-tls-connect._tcp" not in line:
            continue
        name = (line.split("\t")[0] if "\t" in line else line.split()[0]).strip()
        if not name.startswith("adb-"):
            continue
        serial = f"{name}._adb-tls-connect._tcp"
        if serial in connected:
            continue
        try:
            res = await _run_adb("connect", serial, timeout=8)
        except Exception:
            continue
        if "connected" in res.lower():
            log_event("info", "adb", f"Auto-connected wireless device {serial}")


async def _adb_keeper_loop():
    """Background task: keep paired wireless devices attached (see _adb_autoconnect)."""
    while True:
        try:
            await _adb_autoconnect()
        except Exception as exc:
            log_event("warning", "adb", f"ADB keeper error: {exc}")
        await asyncio.sleep(15)


# serial -> hardware id (ro.serialno). Lets the frontend recognise when one
# physical phone is reachable under several ADB serials (e.g. an ip:port
# address *and* its stable mDNS "…._adb-tls-connect._tcp" name) and collapse
# the duplicate so the grid never shows the same device twice.
_hwid_cache: Dict[str, str] = {}


async def _hw_id(serial: str) -> str:
    """Return a stable hardware id for *serial* (cached). Empty if unknown."""
    if serial in _hwid_cache:
        return _hwid_cache[serial]
    try:
        out = (await _run_adb("-s", serial, "shell", "getprop", "ro.serialno",
                              timeout=5)).strip()
        # A blank / obviously-bogus value is not worth caching as authoritative.
        if out and "error" not in out.lower():
            _hwid_cache[serial] = out
        return out
    except Exception:
        return ""


async def _discover_devices() -> list[dict]:
    """Return list of reachable ADB devices, each tagged with a hardware id."""
    result = []
    try:
        devices = await adb_lib.list()
        online = [
            d for d in devices
            if (d.state.value if hasattr(d.state, "value") else str(d.state)) == "device"
        ]
        # Resolve hardware ids in parallel so auto-refresh stays snappy.
        hw_ids = await asyncio.gather(
            *(_hw_id(d.serial) for d in online), return_exceptions=True
        )
        hw_map = {
            d.serial: (hw if isinstance(hw, str) else "")
            for d, hw in zip(online, hw_ids)
        }
        for d in devices:
            state = d.state.value if hasattr(d.state, "value") else str(d.state)
            result.append({
                "serial": d.serial,
                "state": state,
                "connected": d.serial in _devices,
                "hw_id": hw_map.get(d.serial, ""),
            })
    except Exception as exc:
        log_event("warning", "adb", f"ADB discovery failed: {exc}")
    return result


async def _connect_device(serial: str) -> dict:
    """Set up ADB transport + PortalClient for *serial*."""
    if serial in _devices:
        log_event("info", "connect", f"Already connected: {serial}", serial)
        return {"status": "already_connected", "serial": serial}

    try:
        log_event("info", "connect", f"Connecting to {serial} via ADB…", serial)

        # For wireless serials, (re)establish the ADB link and verify the device
        # is actually online — otherwise a stale ip:port would connect a phantom
        # that fails on every subsequent call.
        if ":" in serial and not serial.endswith("._tcp"):
            try:
                await _run_adb("connect", serial, timeout=8)
            except Exception:
                pass
        state = (await _run_adb("-s", serial, "get-state", timeout=6)).strip()
        if state != "device":
            raise RuntimeError(f"device not reachable (adb state: {state or 'none'})")

        device = await adb_lib.device(serial=serial)
        log_event("info", "adb", f"ADB device object obtained for {serial}", serial)

        log_event("info", "portal", f"Creating PortalClient (prefer_tcp=True)…", serial)
        client = PortalClient(device, prefer_tcp=True)

        log_event("info", "portal", f"Calling client.connect()…", serial)
        await client.connect()

        if client.tcp_available:
            log_event("info", "tcp",
                f"TCP established at {getattr(client, 'tcp_base_url', '?')}",
                serial,
            )
        else:
            log_event("warning", "tcp",
                "TCP unavailable — falling back to content-provider mode",
                serial,
            )

        _devices[serial] = client

        # Start background event poller
        task = asyncio.create_task(_poll_events(serial))
        _event_tasks[serial] = task
        _event_queues.setdefault(serial, set())

        # Start health-check loop
        health = asyncio.create_task(_health_check_loop(serial))
        _health_tasks[serial] = health

        log_event("info", "connect", f"Connected successfully", serial)
        return {"status": "connected", "serial": serial}
    except Exception as exc:
        log_event("error", "connect", f"Connect failed: {exc}", serial)
        raise HTTPException(status_code=502, detail=str(exc))


async def _disconnect_device(serial: str, notify: bool = True):
    """Tear down a device connection.

    If *notify* is True, broadcast a 'disconnected' event to the
    frontend before cleaning up.
    """
    if notify:
        _broadcast_event(serial, {"_event": "disconnected", "_ts": time.time()})

    task = _event_tasks.pop(serial, None)
    if task:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    client = _devices.pop(serial, None)
    _event_queues.pop(serial, None)
    _health_tasks.pop(serial, None)

    # Wake any MJPEG viewers so their streams close, then drop cached frames.
    _notify_frame(serial)
    cap = _capture_tasks.pop(serial, None)
    if cap:
        cap.cancel()
    _frame_cache.pop(serial, None)
    _frame_version.pop(serial, None)

    if client:
        log_event("info", "connect", f"Disconnected device", serial)


async def _reconnect_device(serial: str) -> bool:
    """Try to re-establish the TCP connection to *serial*.

    Returns True on success, False if the device is no longer reachable.
    """
    log_event("info", "reconnect", f"Attempting reconnect…", serial)
    try:
        # For a wireless (ip:port) device, a dropped TCP link needs an explicit
        # `adb connect` to come back — just re-grabbing the handle isn't enough.
        if ":" in serial and not serial.endswith("._tcp"):
            try:
                await _run_adb("connect", serial, timeout=8)
            except Exception:
                pass

        # Verify the device is actually reachable. adb_lib.device() hands back a
        # handle for a phantom serial (e.g. a wireless port that has since
        # rotated away), so without this check reconnect would falsely "succeed"
        # forever and every capture/state call would fail with 'not found'.
        state = (await _run_adb("-s", serial, "get-state", timeout=6)).strip()
        if state != "device":
            log_event("warning", "reconnect",
                f"Device not reachable (adb state: {state or 'none'})", serial)
            return False

        device = await adb_lib.device(serial=serial)
        log_event("info", "adb", f"Reconnect: ADB device obtained", serial)
        client = PortalClient(device, prefer_tcp=True)
        await client.connect()

        if not client.tcp_available:
            log_event("warning", "reconnect",
                "TCP unavailable after reconnect — using content-provider mode",
                serial,
            )

        _devices[serial] = client
        log_event("info", "reconnect", f"Reconnected successfully", serial)
        return True
    except Exception as exc:
        log_event("warning", "reconnect", f"Reconnect failed: {exc}", serial)
        return False


async def _poll_events(serial: str):
    """Background worker: poll Portal state + health-check, auto-reconnect."""
    failures = 0
    MAX_FAILURES = 3

    while True:
        client = _devices.get(serial)
        if not client:
            # Connection dropped — try to reconnect
            failures += 1
            log_event("warning", "reconnect",
                f"No client (failure {failures}/{MAX_FAILURES})", serial)
            if failures >= MAX_FAILURES:
                log_event("error", "reconnect",
                    f"Unreachable after {failures} attempts — removing", serial)
                await _disconnect_device(serial, notify=True)
                return
            ok = await _reconnect_device(serial)
            if ok:
                failures = 0
                log_event("info", "reconnect", f"Reconnect succeeded, resuming poll", serial)
                client = _devices.get(serial)
                _broadcast_event(serial, {
                    "_event": "reconnected",
                    "_ts": time.time(),
                })
                await asyncio.sleep(1)
                continue
            await asyncio.sleep(3)
            continue

        try:
            await asyncio.sleep(0.5)
            if client.tcp_available:
                async with httpx.AsyncClient() as http:
                    state_resp = await client._tcp_request(
                        http,
                        "GET",
                        f"{client.tcp_base_url}/state",
                        timeout=5,
                    )
                    if state_resp.status_code == 200:
                        raw = state_resp.json()
                    else:
                        failures += 1
                        log_event("warning", "portal",
                            f"State poll returned HTTP {state_resp.status_code}",
                            serial)
                        raw = None
            else:
                # Content-provider fallback (no TCP available)
                raw = await client.get_state()

            if raw is not None:
                data = _serialize_state(raw)
                await _enrich_device_context(serial, data)
                data["_event"] = "state_update"
                data["_ts"] = time.time()
                _broadcast_event(serial, data)
                failures = 0  # reset on success
        except asyncio.CancelledError:
            break
        except Exception as exc:
            failures += 1
            log_event("warning", "portal",
                f"State poll error ({failures}/{MAX_FAILURES}): {exc}", serial)
            if failures >= MAX_FAILURES:
                log_event("warning", "reconnect",
                    f"{failures} consecutive failures — forcing reconnect", serial)
                # Force client removal to trigger reconnect loop above
                _devices.pop(serial, None)
            await asyncio.sleep(2)


# ── Health-check ──────────────────────────────────────────────────────────


_health_tasks: Dict[str, asyncio.Task] = {}


async def _health_check_loop(serial: str):
    """Periodically ping the device, auto-reconnect or cleanup on failure."""
    while True:
        try:
            await asyncio.sleep(10)
            client = _devices.get(serial)
            if not client:
                continue

            # Fast ping via HTTP (falls back to content provider if no TCP)
            try:
                if client.tcp_available:
                    async with httpx.AsyncClient() as http:
                        r = await client._tcp_request(
                            http, "GET", f"{client.tcp_base_url}/state_full",
                            timeout=5,
                        )
                        if r.status_code != 200:
                            raise RuntimeError(f"HTTP {r.status_code}")
                else:
                    await client.get_state()
                log_event("debug", "health", f"Health check passed", serial)
                continue
            except Exception as exc:
                log_event("warning", "health",
                    f"Health check failed ({exc}) — reconnecting…", serial)
                _devices.pop(serial, None)
                ok = await _reconnect_device(serial)
                if ok:
                    _broadcast_event(serial, {
                        "_event": "reconnected",
                        "_ts": time.time(),
                    })
                else:
                    await _disconnect_device(serial, notify=True)
                    return
        except asyncio.CancelledError:
            break


def _broadcast_event(serial: str, data: dict):
    """Push *data* to every subscriber queue for *serial*."""
    queues = _event_queues.get(serial)
    if not queues:
        return
    dead = set()
    for q in queues:
        try:
            q.put_nowait(data)
        except asyncio.QueueFull:
            dead.add(q)
    queues -= dead


# ── Live frame capture ─────────────────────────────────────────────────────


async def _grab_png(serial: str, client: PortalClient) -> bytes:
    """Capture one screenshot as PNG bytes via the fastest available path.

    TCP (Portal HTTP server) is used when available; otherwise we shell out to
    ``adb exec-out screencap -p``. exec-out streams straight to stdout with no
    on-device temp file, so it is both faster than the pull-a-file method and
    free of the temp-file races that plagued concurrent viewers.
    """
    if client.tcp_available:
        async with httpx.AsyncClient() as http:
            r = await client._tcp_request(
                http, "GET", f"{client.tcp_base_url}/screenshot", timeout=10
            )
            if r.status_code == 200:
                data = r.json()
                inner = data.get("result") or data.get("data")
                if inner:
                    return base64.b64decode(inner)
        raise RuntimeError("TCP screenshot returned no image")

    proc = await asyncio.create_subprocess_exec(
        ADB_BIN, "-s", serial, "exec-out", "screencap", "-p",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await asyncio.wait_for(proc.communicate(), timeout=15)
    if proc.returncode != 0 or not out:
        raise RuntimeError(f"screencap failed: {err.decode()[:160]}")
    return out


def _png_to_jpeg(png: bytes) -> bytes:
    """Downscale a PNG screenshot to a small, consistent JPEG for streaming."""
    im = Image.open(BytesIO(png))
    im.load()
    w, h = im.size
    if w > STREAM_WIDTH:
        im = im.resize((STREAM_WIDTH, round(h * STREAM_WIDTH / w)))
    buf = BytesIO()
    im.convert("RGB").save(buf, "JPEG", quality=STREAM_JPEG_QUALITY)
    return buf.getvalue()


def _notify_frame(serial: str):
    """Wake every viewer waiting on this device's frame condition."""
    cond = _frame_conds.get(serial)
    if cond is None:
        return

    async def _pulse():
        async with cond:
            cond.notify_all()

    asyncio.create_task(_pulse())


async def _capture_loop(serial: str):
    """Continuously capture → encode → publish frames while viewers watch."""
    fail = 0
    while _stream_viewers.get(serial, 0) > 0 and serial in _devices:
        client = _devices.get(serial)
        if not client:
            break
        try:
            png = await _grab_png(serial, client)
            jpeg = await asyncio.to_thread(_png_to_jpeg, png)
            cond = _frame_conds.setdefault(serial, asyncio.Condition())
            async with cond:
                _frame_cache[serial] = jpeg
                _frame_version[serial] = _frame_version.get(serial, 0) + 1
                cond.notify_all()
            fail = 0
            # Yield + cap the ceiling FPS; the device is the real limiter, but
            # a fast TCP path could otherwise spin this loop hot.
            await asyncio.sleep(0.05)
        except Exception as exc:
            fail += 1
            if fail <= 2 or fail % 15 == 0:
                log_event("warning", "screenshot", f"Capture failed: {exc}", serial)
            await asyncio.sleep(min(0.5 * fail, 3.0))
    _capture_tasks.pop(serial, None)


def _ensure_capture(serial: str):
    """Start (or restart) the background capture loop for *serial*."""
    _frame_conds.setdefault(serial, asyncio.Condition())
    task = _capture_tasks.get(serial)
    if task is None or task.done():
        _capture_tasks[serial] = asyncio.create_task(_capture_loop(serial))


# ── Lifespan ──────────────────────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    log_event("info", "system", "Portal WebApp starting…")
    keeper = asyncio.create_task(_adb_keeper_loop())
    yield
    log_event("info", "system", "Shutting down…")
    keeper.cancel()
    for serial in list(_devices.keys()):
        await _disconnect_device(serial)


# ── FastAPI app ──────────────────────────────────────────────────────────

app = FastAPI(title="Portal WebApp", version="1.0.0", lifespan=lifespan)

# ── API — Device management ──────────────────────────────────────────────


@app.get("/api/devices")
async def list_devices():
    """Discover ADB devices + indicate which are connected."""
    return {"devices": await _discover_devices()}


class ConnectRequest(BaseModel):
    serial: str


@app.post("/api/devices/connect")
async def connect_device(req: ConnectRequest):
    return await _connect_device(req.serial)


@app.post("/api/devices/disconnect")
async def disconnect_device(req: ConnectRequest):
    await _disconnect_device(req.serial, notify=True)
    return {"status": "disconnected", "serial": req.serial}


@app.post("/api/devices/reconnect")
async def reconnect_device(req: ConnectRequest):
    """Force-reconnect a device that was in a bad state."""
    await _disconnect_device(req.serial, notify=True)
    result = await _connect_device(req.serial)
    # On success, rename status so frontend can handle
    result["status"] = "reconnected"
    return result


# ── API — Device state & screenshot ──────────────────────────────────────


def _get_client(serial: str) -> PortalClient:
    c = _devices.get(serial)
    if not c:
        raise HTTPException(404, f"Device {serial} not connected")
    return c


async def _wm_screen_size(serial: str) -> dict:
    """Real display size via `wm size` — a fallback for when the accessibility
    service (which normally reports bounds) is unavailable."""
    try:
        out = await _run_adb("-s", serial, "shell", "wm", "size", timeout=6)
        m = re.search(r"(\d+)x(\d+)", out)
        if m:
            return {"width": int(m.group(1)), "height": int(m.group(2))}
    except Exception:
        pass
    return {"width": 0, "height": 0}


# Battery level (and, for a11y-less devices, screen size) is not in the Portal
# /state payload, so we pull it from adb. These change slowly, so we cache with
# a TTL to keep the ~2s state poll from shelling out to adb on every tick.
_battery_cache: Dict[str, tuple[float, int]] = {}   # serial -> (fetched_at, level)
_screen_size_cache: Dict[str, dict] = {}            # serial -> {width, height}
_BATTERY_TTL = 20.0


async def _battery_level(serial: str) -> int:
    """Current battery percentage via `dumpsys battery` (TTL-cached)."""
    now = time.time()
    hit = _battery_cache.get(serial)
    if hit and now - hit[0] < _BATTERY_TTL:
        return hit[1]
    level = hit[1] if hit else 0
    try:
        out = await _run_adb("-s", serial, "shell", "dumpsys", "battery", timeout=6)
        m = re.search(r"level:\s*(\d+)", out)
        if m:
            level = int(m.group(1))
    except Exception:
        pass
    _battery_cache[serial] = (now, level)
    return level


async def _enrich_device_context(serial: str, data: dict) -> None:
    """Fill in battery and (when the a11y tree was empty) screen size in place.

    Screen size is static per device, so a single `wm size` result is cached and
    reused; battery is refreshed on its own TTL. Both are best-effort — failures
    leave the existing values untouched.
    """
    ctx = data.get("device_context")
    if not isinstance(ctx, dict):
        return

    sb = ctx.get("screen_bounds") or {}
    if not (sb.get("width") and sb.get("height")):
        cached = _screen_size_cache.get(serial)
        if not (cached and cached.get("width") and cached.get("height")):
            cached = await _wm_screen_size(serial)
            if cached.get("width") and cached.get("height"):
                _screen_size_cache[serial] = cached
        if cached.get("width") and cached.get("height"):
            ctx["screen_bounds"] = cached

    if not ctx.get("battery"):
        ctx["battery"] = await _battery_level(serial)


@app.get("/api/devices/{serial}/state")
async def get_device_state(serial: str):
    """Full device state: a11y tree + phone state + screen bounds."""
    client = _get_client(serial)
    try:
        raw = await client.get_state()
    except TimeoutError:
        raise HTTPException(504, "Device state timed out")
    except Exception as exc:
        raise HTTPException(502, str(exc))

    # The Portal reports this when its accessibility service is enabled in
    # settings but not currently bound (a common Android quirk after reboots
    # or app updates). Surface it clearly and still provide a usable screen
    # size so tapping keeps working.
    if isinstance(raw, dict) and raw.get("status") == "error":
        data = {
            "a11y_tree": {},
            "phone_state": {},
            "device_context": {
                "screen_bounds": {"width": 0, "height": 0},
                "current_app": "",
                "battery": 0,
            },
            "a11y_error": raw.get("error") or "Accessibility service unavailable",
        }
        # Recover a usable screen size (so tapping keeps working) and battery
        # even though the accessibility service is unavailable.
        await _enrich_device_context(serial, data)
        return data

    data = _serialize_state(raw)
    await _enrich_device_context(serial, data)
    return data


@app.get("/api/devices/{serial}/screenshot")
async def get_screenshot(serial: str):
    """Return a single JPEG frame.

    Serves the latest frame the background capture loop already produced when
    one is available (instant, zero extra device load); otherwise captures one
    on demand. Prefer ``/stream.mjpeg`` for live viewing.
    """
    client = _get_client(serial)

    cached = _frame_cache.get(serial)
    if cached is not None:
        return Response(content=cached, media_type="image/jpeg")

    try:
        png = await _grab_png(serial, client)
        jpeg = await asyncio.to_thread(_png_to_jpeg, png)
        return Response(content=jpeg, media_type="image/jpeg")
    except Exception as exc:
        log_event("error", "screenshot", f"Screenshot failed: {exc}", serial)
        raise HTTPException(502, str(exc))


@app.get("/api/devices/{serial}/stream.mjpeg")
async def stream_mjpeg(serial: str):
    """Live MJPEG stream (multipart/x-mixed-replace).

    One shared background capture loop feeds every viewer, so device load is
    independent of how many browsers/tiles are watching. Frames are pushed as
    soon as they are captured — no client-side polling.
    """
    if serial not in _devices:
        raise HTTPException(404, "Device not connected")

    boundary = "frame"

    async def generate():
        _stream_viewers[serial] = _stream_viewers.get(serial, 0) + 1
        _ensure_capture(serial)
        cond = _frame_conds.setdefault(serial, asyncio.Condition())
        last_seen = -1
        try:
            while serial in _devices:
                async with cond:
                    await cond.wait_for(
                        lambda: _frame_version.get(serial, 0) != last_seen
                        or serial not in _devices
                    )
                    if serial not in _devices:
                        break
                    frame = _frame_cache.get(serial)
                    last_seen = _frame_version.get(serial, 0)
                if not frame:
                    continue
                yield (
                    b"--" + boundary.encode() + b"\r\n"
                    b"Content-Type: image/jpeg\r\n"
                    b"Content-Length: " + str(len(frame)).encode() + b"\r\n\r\n"
                    + frame + b"\r\n"
                )
        except asyncio.CancelledError:
            pass
        finally:
            _stream_viewers[serial] = max(0, _stream_viewers.get(serial, 0) - 1)

    return StreamingResponse(
        generate(),
        media_type=f"multipart/x-mixed-replace; boundary={boundary}",
        headers={"Cache-Control": "no-cache, no-store", "Connection": "close"},
    )


@app.get("/api/devices/{serial}/ping")
async def ping_device(serial: str):
    client = _get_client(serial)
    try:
        return await client.ping()
    except Exception as exc:
        raise HTTPException(502, str(exc))


_A11Y_SERVICE = "com.mobilerun.portal/.service.MobilerunAccessibilityService"


@app.post("/api/devices/{serial}/enable-a11y")
async def enable_accessibility(serial: str):
    """(Re)bind the Mobilerun accessibility service.

    The service can end up listed-but-not-bound after reboots or app updates,
    which makes the UI tree, app list and element info unavailable. Clearing
    then re-setting the secure setting forces Android to rebind it.
    """
    _get_client(serial)  # ensure the device is connected
    try:
        await _run_adb("-s", serial, "shell", "settings", "put", "secure",
                       "enabled_accessibility_services", "''", timeout=6)
        await _run_adb("-s", serial, "shell", "settings", "put", "secure",
                       "accessibility_enabled", "0", timeout=6)
        await asyncio.sleep(0.8)
        await _run_adb("-s", serial, "shell", "settings", "put", "secure",
                       "enabled_accessibility_services", _A11Y_SERVICE, timeout=6)
        await _run_adb("-s", serial, "shell", "settings", "put", "secure",
                       "accessibility_enabled", "1", timeout=6)
        await asyncio.sleep(1.5)

        client = _devices.get(serial)
        ok = False
        if client:
            try:
                state = await client.get_state()
                ok = isinstance(state, dict) and state.get("status") != "error" \
                    and bool(state.get("a11y_tree"))
            except Exception:
                ok = False
        log_event("info", "connect",
                  f"Accessibility rebind {'succeeded' if ok else 'attempted'}", serial)
        return {"status": "ok" if ok else "attempted"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


# ── API — Actions ────────────────────────────────────────────────────────


class TapRequest(BaseModel):
    x: int
    y: int


@app.post("/api/devices/{serial}/tap")
async def tap(serial: str, req: TapRequest):
    client = _get_client(serial)
    try:
        if client.tcp_available:
            async with httpx.AsyncClient() as http:
                r = await client._tcp_request(
                    http,
                    "POST",
                    f"{client.tcp_base_url}/action/tap",
                    extra_headers={"Content-Type": "application/json"},
                    json={"x": req.x, "y": req.y},
                    timeout=10,
                )
                return {"status": "ok" if r.status_code == 200 else "fail"}
        # fallback: ADB input tap
        await client.device.shell(f"input tap {req.x} {req.y}")
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


class SwipeRequest(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int
    duration_ms: int = 300


@app.post("/api/devices/{serial}/swipe")
async def swipe(serial: str, req: SwipeRequest):
    client = _get_client(serial)
    try:
        if client.tcp_available:
            async with httpx.AsyncClient() as http:
                r = await client._tcp_request(
                    http,
                    "POST",
                    f"{client.tcp_base_url}/action/swipe",
                    extra_headers={"Content-Type": "application/json"},
                    json={
                        "startX": req.x1,
                        "startY": req.y1,
                        "endX": req.x2,
                        "endY": req.y2,
                        "duration": req.duration_ms,
                    },
                    timeout=10,
                )
                return {"status": "ok" if r.status_code == 200 else "fail"}
        await client.device.shell(
            f"input swipe {req.x1} {req.y1} {req.x2} {req.y2} {req.duration_ms}"
        )
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


class TypeRequest(BaseModel):
    text: str
    clear: bool = False


@app.post("/api/devices/{serial}/type")
async def type_text(serial: str, req: TypeRequest):
    """Run a natural-language command on the device using mobilerun run CLI.

    Example: "Open settings and turn on dark mode"
    """
    if not req.text.strip():
        raise HTTPException(400, "command text is required")

    log_event("info", "mobilerun",
        f"run command: {req.text[:120]!r}", serial)

    try:
        args = [
            str(MOBILERUN_CLI), "run", req.text,
            "-d", serial,
            "--no-stream",
        ]

        # Read provider + model from config so the CLI doesn't need to guess.
        # Prefer the canonical provider token ("anthropic_oauth") over the
        # generic family ("anthropic"), which the CLI rejects.
        config = _load_config()
        mgr_cfg = ((config or {}).get("llm_profiles") or {}).get("manager") or {}
        provider = mgr_cfg.get("provider") or mgr_cfg.get("provider_family") or ""
        model = mgr_cfg.get("model") or ""
        if provider and model:
            args += ["--provider", provider, "--model", model]
        if mgr_cfg.get("base_url"):
            args += ["--base_url", mgr_cfg["base_url"]]

        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        # mobilerun run can take many agent steps — 5 min timeout
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=300,
        )

        out = stdout.decode().strip()
        err = stderr.decode().strip()

        if proc.returncode != 0:
            log_event("error", "mobilerun",
                f"run failed (code {proc.returncode}): {err or out[:200]}",
                serial)
            raise HTTPException(502,
                f"mobilerun run failed: {err or out[:200]}")

        log_event("info", "mobilerun",
            f"run completed (exit 0, {len(out)} chars)", serial)

        return {
            "status": "ok",
            "output": out,
            "stderr": err,
        }

    except asyncio.TimeoutError:
        log_event("error", "mobilerun",
            f"run timed out after 300s", serial)
        raise HTTPException(504, "mobilerun run timed out")
    except HTTPException:
        raise
    except Exception as exc:
        log_event("error", "mobilerun",
            f"run exception: {exc}", serial)
        raise HTTPException(502, str(exc))


class RunRequest(BaseModel):
    """A natural-language task to run on the device via the mobilerun agent."""
    text: str
    reasoning: bool = False
    vision: bool = False
    steps: int = 0  # 0 → let the config / CLI default decide


def _build_run_args(serial: str, req: "RunRequest") -> list[str]:
    """Assemble the `mobilerun run` argv shared by the blocking + streaming paths."""
    args = [str(MOBILERUN_CLI), "run", req.text, "-d", serial]

    config = _load_config()
    mgr_cfg = ((config or {}).get("llm_profiles") or {}).get("manager") or {}
    # Prefer the canonical CLI provider token (e.g. "anthropic_oauth"). The
    # generic "provider_family" ("anthropic") is NOT a value the CLI accepts —
    # passing it makes `mobilerun run` abort with "Unsupported provider".
    provider = mgr_cfg.get("provider") or mgr_cfg.get("provider_family") or ""
    model = mgr_cfg.get("model") or ""
    if provider and model:
        args += ["--provider", provider, "--model", model]
    if mgr_cfg.get("base_url"):
        args += ["--base_url", mgr_cfg["base_url"]]

    if req.reasoning:
        args += ["--reasoning"]
    else:
        args += ["--no-reasoning"]
    if req.vision:
        args += ["--vision"]
    if req.steps and req.steps > 0:
        args += ["--steps", str(req.steps)]
    return args


@app.post("/api/devices/{serial}/run-stream")
async def run_stream(serial: str, req: RunRequest):
    """Run a natural-language task, streaming the agent's live output.

    Unlike ``/type`` (which blocks for up to 5 minutes and returns one lump of
    text), this pushes the agent's step-by-step console output to the browser as
    it happens, so the operator can watch the task progress in real time. The
    stream ends with a ``__DONE__ <exit_code>`` sentinel line.
    """
    if not req.text.strip():
        raise HTTPException(400, "command text is required")
    if serial not in _devices:
        raise HTTPException(404, f"Device {serial} not connected")

    log_event("info", "mobilerun", f"run-stream: {req.text[:120]!r}", serial)
    # NOTE: do NOT pass --stream. That flag streams LLM *tokens* to the console,
    # which the anthropic_oauth backend doesn't implement (raises
    # NotImplementedError). The agent's step-by-step progress logs are emitted
    # regardless, so we still get live output with --no-stream.
    args = _build_run_args(serial, req) + ["--no-stream"]

    # Unbuffered so the agent's log lines reach the browser as they happen
    # instead of sitting in a block-buffered pipe.
    env = {**os.environ, "PYTHONUNBUFFERED": "1"}

    async def generate():
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                env=env,
            )
        except Exception as exc:
            yield f"failed to launch agent: {exc}\n".encode()
            yield b"__DONE__ 1\n"
            return

        try:
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                yield line
            await proc.wait()
            log_event("info", "mobilerun",
                      f"run-stream finished (exit {proc.returncode})", serial)
            yield f"__DONE__ {proc.returncode}\n".encode()
        except asyncio.CancelledError:
            # Client navigated away / aborted — don't leave the agent running.
            if proc.returncode is None:
                proc.terminate()
            raise

    return StreamingResponse(
        generate(),
        media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


class ButtonRequest(BaseModel):
    button: str  # back, home, menu, enter, etc.


@app.post("/api/devices/{serial}/button")
async def press_button(serial: str, req: ButtonRequest):
    client = _get_client(serial)
    key_map = {
        "back": 4, "home": 3, "menu": 82, "enter": 66,
        "delete": 67, "escape": 111, "tab": 61, "space": 62,
        "search": 84, "power": 26, "volume_up": 24, "volume_down": 25,
    }
    code = key_map.get(req.button.lower())
    if code is None:
        raise HTTPException(400, f"Unknown button: {req.button}")

    try:
        if client.tcp_available:
            async with httpx.AsyncClient() as http:
                r = await client._tcp_request(
                    http,
                    "POST",
                    # Portal dispatcher route is /action/key with {key_code};
                    # keyboardKey() internally maps BACK/HOME to global actions
                    # and routes ENTER/MENU/etc. to the IME. (There is no
                    # /action/globalAction route — that path always 400'd.)
                    f"{client.tcp_base_url}/action/key",
                    extra_headers={"Content-Type": "application/json"},
                    json={"key_code": code},
                    timeout=10,
                )
            # The Portal replies HTTP 200 even when the action fails at the app
            # level (e.g. MENU when its IME isn't active/selected), signalling the
            # real outcome only in the JSON body. Treat a non-"success" body as a
            # miss and fall through to the ADB keyevent below, which handles every
            # navigation key reliably. This also stops us reporting "ok" for a
            # press that never landed.
            handled = False
            if r.status_code == 200:
                try:
                    handled = (r.json() or {}).get("status") == "success"
                except Exception:
                    handled = True  # non-JSON 200 → assume the Portal handled it
            if handled:
                return {"status": "ok"}
        # Fallback: raw ADB keyevent — used when TCP is unavailable, or when the
        # Portal accepted the request but couldn't perform the key.
        await client.device.shell(f"input keyevent {code}")
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


@app.post("/api/devices/{serial}/open-app")
async def open_app(serial: str, req: dict):
    """Open an app by package name."""
    client = _get_client(serial)
    package = req.get("package", "")
    if not package:
        raise HTTPException(400, "package required")
    try:
        if client.tcp_available:
            async with httpx.AsyncClient() as http:
                r = await client._tcp_request(
                    http,
                    "POST",
                    f"{client.tcp_base_url}/action/startApp",
                    extra_headers={"Content-Type": "application/json"},
                    json={"package": package},
                    timeout=10,
                )
                return {"status": "ok" if r.status_code == 200 else "fail"}
        await client.device.shell(
            f"monkey -p {package} 1"
        )
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


@app.get("/api/devices/{serial}/apps")
async def list_apps(serial: str):
    """Installed launchable apps."""
    client = _get_client(serial)
    try:
        apps = await client.get_apps(include_system=False)
        return {"apps": apps}
    except Exception as exc:
        raise HTTPException(502, str(exc))


# ── API — Clipboard ──────────────────────────────────────────────────────


@app.get("/api/devices/{serial}/clipboard")
async def get_clipboard(serial: str):
    client = _get_client(serial)
    try:
        output = await client.device.shell(
            f"content query --uri {portal_content_uri(PORTAL_PACKAGE_NAME, 'clipboard/get')}"
        )
        # Parse the content-provider envelope rather than returning the raw
        # "Row: 0 result=…" line. Surface Portal-side errors (e.g. the Mobilerun
        # keyboard not being selected) as a clean message instead of leaking JSON.
        parsed = client._parse_content_provider_output(output)
        if isinstance(parsed, dict):
            if parsed.get("status") == "error" or parsed.get("error"):
                return {"clipboard": "", "error": parsed.get("error") or "Clipboard unavailable"}
            text = parsed.get("result") or parsed.get("data") or parsed.get("text") or ""
            return {"clipboard": text if isinstance(text, str) else json.dumps(text)}
        if isinstance(parsed, str):
            return {"clipboard": parsed}
        return {"clipboard": output.strip()}
    except Exception as exc:
        raise HTTPException(502, str(exc))


class ClipboardRequest(BaseModel):
    text: str


@app.post("/api/devices/{serial}/clipboard")
async def set_clipboard(serial: str, req: ClipboardRequest):
    client = _get_client(serial)
    try:
        encoded = base64.b64encode(req.text.encode()).decode()
        await client.device.shell(
            f'content insert --uri {portal_content_uri(PORTAL_PACKAGE_NAME, "clipboard/set")} '
            f'--bind text_base64:s:"{encoded}"'
        )
        return {"status": "ok"}
    except Exception as exc:
        raise HTTPException(502, str(exc))


# ── API — Event stream (SSE) ─────────────────────────────────────────────


@app.get("/api/devices/{serial}/events/stream")
async def event_stream(serial: str):
    """Server-Sent Events stream of device state updates.

    Closes itself when the device is disconnected or removed.
    """
    if serial not in _devices:
        raise HTTPException(404, "Device not connected")

    queue: asyncio.Queue = asyncio.Queue(maxsize=128)
    _event_queues.setdefault(serial, set()).add(queue)

    async def generate():
        try:
            while True:
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=5.0)
                    yield f"data: {json.dumps(data, default=str)}\n\n"
                except asyncio.TimeoutError:
                    # Periodic keepalive; also check if device is still connected
                    if serial not in _devices:
                        # Device was removed — tell the frontend and close
                        yield f"data: {json.dumps({'_event': 'disconnected', '_ts': time.time()})}\n\n"
                        return
                    yield ": keepalive\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            queues = _event_queues.get(serial)
            if queues:
                queues.discard(queue)

    return StreamingResponse(generate(), media_type="text/event-stream")


# ── API — Device info ────────────────────────────────────────────────────


@app.get("/api/devices/{serial}/info")
async def device_info(serial: str):
    client = _get_client(serial)
    try:
        props = await client.device.shell("getprop ro.product.model")
        model = props.strip()
        sdk_raw = await client.device.shell("getprop ro.build.version.sdk")
        android_raw = await client.device.shell("getprop ro.build.version.release")
        portal_ver = await client.get_version()
        return {
            "serial": serial,
            "model": model or "unknown",
            "sdk": sdk_raw.strip(),
            "android": android_raw.strip(),
            "portal_version": portal_ver,
        }
    except Exception as exc:
        raise HTTPException(502, str(exc))


class LogsQuery(BaseModel):
    serial: str = ""
    category: str = ""
    level: str = ""
    limit: int = 200
    since: float = 0.0


@app.get("/api/logs")
async def get_logs(
    serial: str = "",
    category: str = "",
    level: str = "",
    limit: int = 200,
    since: float = 0.0,
):
    """Return structured log entries, newest first. All params optional."""
    entries = list(reversed(_log_buffer))
    if serial:
        entries = [e for e in entries if e["serial"] == serial]
    if category:
        entries = [e for e in entries if e["category"] == category]
    if level:
        entries = [e for e in entries if e["level"] == level.upper()]
    if since:
        entries = [e for e in entries if e["ts"] > since]
    return {
        "entries": entries[:limit],
        "total": len(entries),
        "categories": sorted(LOG_CATEGORIES),
    }


# ── API — Mobilerun Configuration ─────────────────────────────────────────


class ConfigUpdateRequest(BaseModel):
    """Partial config keys to merge into the YAML."""
    data: dict


class ProviderConfigRequest(BaseModel):
    provider: str
    model: str = ""
    api_key: str = ""
    base_url: str = ""
    auth_mode: str = ""


@app.get("/api/config")
async def get_config():
    """Return the current mobilerun configuration."""
    return _load_config()


@app.post("/api/config")
async def update_config(req: ConfigUpdateRequest):
    """Merge partial updates into the mobilerun config YAML."""
    config = _load_config()

    def deep_merge(base: dict, overlay: dict):
        for k, v in overlay.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                deep_merge(base[k], v)
            else:
                base[k] = v

    deep_merge(config, req.data)
    # api_key in llm_profiles breaks the mobilerun SDK — strip it
    profiles = config.get("llm_profiles") or {}
    for pname in profiles:
        profiles[pname].pop("api_key", None)
    _save_config(config)
    log_event("info", "config", f"Updated keys: {list(req.data.keys())}")
    return {"status": "ok", "config": config}


@app.post("/api/config/provider")
async def configure_provider(req: ProviderConfigRequest):
    """Run mobilerun configure CLI to set up an LLM provider."""
    args = [str(MOBILERUN_CLI), "configure", "--provider", req.provider]
    if req.model:
        args += ["--model", req.model]
    if req.api_key:
        args += ["--api-key", req.api_key]
    if req.base_url:
        args += ["--base-url", req.base_url]
    if req.auth_mode:
        args += ["--auth-mode", req.auth_mode]

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)

        if proc.returncode != 0:
            err = stderr.decode().strip() or stdout.decode().strip()
            raise HTTPException(502, f"mobilerun configure failed: {err}")

        log_event("info", "config", f"Provider configured: {req.provider}")
        return {"status": "ok", "output": stdout.decode().strip()}
    except asyncio.TimeoutError:
        raise HTTPException(504, "mobilerun configure timed out")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, str(exc))


_PROVIDER_META = {
    "gemini": {"models": ["gemini-3.1-flash-lite", "gemini-3.1-flash", "gemini-3.1-pro"], "auth_modes": ["auto", "api_key", "oauth"]},
    "openai": {"models": ["gpt-5", "gpt-5-mini", "o4-mini", "o3"], "auth_modes": ["api_key", "oauth"]},
    "anthropic": {"models": ["claude-sonnet-4", "claude-haiku-4", "claude-opus-4"], "auth_modes": ["api_key", "oauth"]},
    "ollama": {"models": [], "auth_modes": ["local"]},
    "openai_like": {"models": [], "auth_modes": ["api_key"]},
    "minimax": {"models": [], "auth_modes": ["api_key"]},
    "zai": {"models": [], "auth_modes": ["api_key"]},
}


@app.get("/api/config/providers")
async def list_providers():
    """Return known provider metadata (model lists, auth modes)."""
    return {"providers": _PROVIDER_META}


# ── Serve frontend ───────────────────────────────────────────────────────


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html")


# Mount static files
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ── Main ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    import uvicorn

    import os
    port = int(os.environ.get("PORT", 3080))
    uvicorn.run("main:app", host="0.0.0.0", port=port, reload=True)
