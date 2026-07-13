/**
 * Portal WebApp — Frontend Controller
 *
 * Manages device discovery, live screen streaming, UI tree, controls,
 * event log, app launcher, clipboard, config, and logs for remote
 * Android devices via the Portal APK.
 */

/* ── State ────────────────────────────────────────────────────────── */

const state = {
  devices: [],
  activeSerial: null,
  connectedSerials: new Set(),
  connectingSerials: new Set(),
  screenMode: 'tap',
  screenSize: { w: 0, h: 0 },
  imgSize: { w: 0, h: 0 },
  eventSource: null,
  eventBuf: [],
  viewMode: 'single',
  autoConnect: false,
};

/* ── DOM helpers ─────────────────────────────────────────────────── */

const $ = (s) => document.querySelector(s);
const $$ = (s) => document.querySelectorAll(s);

const Dom = {
  deviceList:      $('#device-list'),
  deviceCount:     $('#device-count'),
  refreshBtn:      $('#refresh-devices'),
  statusIndicator: $('#status-indicator'),
  deviceLabel:     $('#active-device-label'),
  singleView:      $('#single-view'),
  screenStage:     $('#screen-stage'),
  screen:          $('#live-screen'),
  screenOverlay:   $('#screen-overlay'),
  clickRipple:     $('#click-ripple'),
  controls:        $('#controls'),
  modeBtns:        $$('.mode-btn'),
  commandInput:    $('#command-input'),
  sendBtn:         $('#send-btn'),
  clearBtn:        $('#clear-btn'),
  tabs:            $$('.tab'),
  panes:           $$('.tab-pane'),
  treeRoot:        $('#tree-root'),
  appGrid:         $('#app-grid'),
  eventLog:        $('#event-log'),
  clipGet:         $('#clipboard-get'),
  clipSet:         $('#clipboard-set'),
  clipText:        $('#clipboard-text'),
  footerModel:     $('#footer-model'),
  footerAndroid:   $('#footer-android'),
  footerPortal:    $('#footer-portal'),
  viewSingleBtn:   $('#view-single'),
  viewGridBtn:     $('#view-grid'),
  viewFullscreenBtn:$('#view-fullscreen'),
  gridBadge:       $('#grid-badge'),
  gridView:        $('#grid-view'),
  main:            $('.main'),
  connectAllBtn:   $('#connect-all'),
  disconnectAllBtn:$('#disconnect-all'),
  runTasks:        $('#run-tasks'),
  runTargetLabel:  $('#run-target-label-text'),
  targetHint:      $('#target-hint'),
  runReasoning:    $('#run-reasoning'),
  runVision:       $('#run-vision'),
  runSteps:        $('#run-steps'),
  runGo:           $('#run-go'),
  runStop:         $('#run-stop'),
  runClear:        $('#run-clear'),
  runConsole:      $('#run-console'),
  autoConnect:     $('#auto-connect'),
};

/* ── API helpers ─────────────────────────────────────────────────── */

const api = {
  async get(path) {
    const r = await fetch(path);
    if (!r.ok) throw new Error(`GET ${path} -> ${r.status}`);
    return r.json();
  },
  async post(path, body) {
    const r = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
    if (!r.ok) throw new Error(`POST ${path} -> ${r.status}`);
    return r.json();
  },
};

/* ── Device management ───────────────────────────────────────────── */

async function refreshDevices() {
  try {
    const data = await api.get('/api/devices');
    state.devices = data.devices || [];
    reconcileConnectedState();
    renderDeviceList();
    const n = dedupedDevices().length;
    Dom.deviceCount.textContent = `${n} device${n !== 1 ? 's' : ''}`;
    // Re-render the grid on every refresh so newly discovered (but
    // unconnected) devices appear as tiles with a Connect button.
    if (state.viewMode === 'grid') renderGridView();
    // Auto-connect if enabled
    if (state.autoConnect) {
      autoConnectDevices();
    }
  } catch (err) {
    Dom.deviceList.innerHTML = `<div class="empty-state"><p>ADB error: ${err.message}</p></div>`;
  }
}

function reconcileConnectedState() {
  const seen = new Set(state.devices.map(d => d.serial));
  let changed = false;

  for (const d of state.devices) {
    if (d.connected && !state.connectedSerials.has(d.serial)) {
      state.connectedSerials.add(d.serial);
      changed = true;
    } else if (!d.connected && state.connectedSerials.has(d.serial)) {
      state.connectedSerials.delete(d.serial);
      changed = true;
    }
  }
  for (const serial of Array.from(state.connectedSerials)) {
    if (!seen.has(serial)) {
      state.connectedSerials.delete(serial);
      changed = true;
    }
  }

  if (changed) {
    updateGridBadge();
    if (state.viewMode === 'grid') renderGridView();
  }
}

function deviceKind(serial, hwId) {
  if (serial.startsWith('emulator') || (hwId || '').toUpperCase().startsWith('EMULATOR')) return 'emulator';
  if (serial.endsWith('._tcp') || /:\d+$/.test(serial)) return 'wireless';
  return 'usb';
}

function dedupedDevices() {
  const groups = new Map();
  for (const d of state.devices) {
    const key = d.hw_id || d.serial;
    let g = groups.get(key);
    if (!g) { g = { serials: [], state: d.state, hw_id: d.hw_id || '' }; groups.set(key, g); }
    g.serials.push(d.serial);
  }
  return Array.from(groups.values()).map(g => {
    const primary =
      g.serials.find(s => state.connectedSerials.has(s)) ||
      g.serials.find(s => /:\d+$/.test(s) && !s.endsWith('._tcp')) ||
      g.serials.find(s => s.startsWith('emulator')) ||
      g.serials[0];
    return {
      serial: primary,
      state: g.state,
      hw_id: g.hw_id,
      aliases: g.serials.filter(s => s !== primary),
      kind: deviceKind(primary, g.hw_id),
    };
  });
}

function primarySerialOf(serial) {
  const d = state.devices.find(x => x.serial === serial);
  const hw = d?.hw_id;
  if (!hw) return serial;
  const grp = dedupedDevices().find(g => g.hw_id === hw);
  return grp ? grp.serial : serial;
}

function renderDeviceList() {
  const groups = dedupedDevices();
  if (!groups.length) {
    Dom.deviceList.innerHTML = `<div class="empty-state"><p>No ADB devices found</p><p style="font-size:11px">Connect a device via USB or TCP, then refresh</p></div>`;
    return;
  }

  Dom.deviceList.innerHTML = groups.map(g => {
    const serial = g.serial;
    const active = serial === state.activeSerial ? 'active' : '';
    const connected = state.connectedSerials.has(serial) ? 'connected' : '';
    const connecting = state.connectingSerials.has(serial) ? 'connecting' : '';
    const kindLabel = { emulator: 'Virtual', wireless: 'Wi-Fi', usb: 'USB' }[g.kind] || g.state;
    const btnLabel = connecting ? 'Connecting' : (connected ? 'Connected' : 'Connect');
    const aliases = g.aliases.length
      ? `<div class="device-aliases">also: ${g.aliases.join(', ')}</div>`
      : '';
    return `
      <div class="device-card ${active}" data-serial="${serial}">
        <div class="device-header">
          <span class="device-kind ${g.kind}">${kindLabel}</span>
          <span class="device-serial">${serial}</span>
        </div>
        <div class="device-meta">
          <span class="device-state">${g.state}</span>
          <button class="btn btn-sm connect-btn ${connected} ${connecting}" data-serial="${serial}" ${connecting ? 'disabled' : ''}>
            ${btnLabel}
          </button>
        </div>
        ${aliases}
      </div>
    `;
  }).join('');

  Dom.deviceList.querySelectorAll('.device-card').forEach(el => {
    el.addEventListener('click', (e) => {
      if (e.target.closest('.connect-btn')) return;
      selectDevice(el.dataset.serial);
    });
  });

  Dom.deviceList.querySelectorAll('.connect-btn').forEach(btn => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const serial = btn.dataset.serial;
      if (state.connectedSerials.has(serial)) {
        await disconnectDevice(serial);
      } else {
        await connectDevice(serial);
      }
    });
  });
}

async function autoConnectDevices() {
  const targets = dedupedDevices()
    .map(g => g.serial)
    .filter(serial => !state.connectedSerials.has(serial) && !state.connectingSerials.has(serial));
  if (!targets.length) return;
  addEventLog('action', `Auto-connecting ${targets.length} device(s)...`);
  await Promise.allSettled(
    targets.map(serial => connectDevice(serial, { focus: false }))
  );
}

async function connectDevice(serial, { focus = true } = {}) {
  state.connectingSerials.add(serial);
  renderDeviceList();
  try {
    await api.post('/api/devices/connect', { serial });
    state.connectingSerials.delete(serial);
    state.connectedSerials.add(serial);
    renderDeviceList();
    updateGridBadge();
    if (focus) {
      selectDevice(serial);
      updateFooter(serial);
    } else if (state.viewMode === 'grid') {
      renderGridView();
    }
    return true;
  } catch (err) {
    state.connectingSerials.delete(serial);
    renderDeviceList();
    showToast(`Failed to connect ${serial}: ${err.message}`, 'error');
    return false;
  }
}

async function disconnectDevice(serial) {
  try {
    await api.post('/api/devices/disconnect', { serial });
    state.connectedSerials.delete(serial);
    if (state.activeSerial === serial) {
      stopLiveStream();
      state.activeSerial = null;
      showEmptyScreen();
    }
    renderDeviceList();
    updateGridBadge();
    if (state.viewMode === 'grid') renderGridView();
  } catch (err) {
    showToast(`Failed to disconnect: ${err.message}`, 'error');
  }
}

async function connectAllDevices() {
  const targets = dedupedDevices()
    .map(g => g.serial)
    .filter(serial => !state.connectedSerials.has(serial));
  if (!targets.length) {
    showToast('All discovered devices are already connected', 'info');
    return;
  }
  Dom.connectAllBtn.disabled = true;
  addEventLog('action', `Connecting ${targets.length} device(s)...`);
  const results = await Promise.allSettled(
    targets.map(serial => connectDevice(serial, { focus: false }))
  );
  Dom.connectAllBtn.disabled = false;
  const ok = results.filter(r => r.status === 'fulfilled' && r.value).length;
  addEventLog('info', `Connected ${ok}/${targets.length} device(s)`);
  if (!state.activeSerial) {
    const firstOk = targets.find((_, i) => results[i].status === 'fulfilled' && results[i].value);
    if (firstOk) selectDevice(firstOk);
  }
}

async function disconnectAllDevices() {
  const targets = Array.from(state.connectedSerials);
  if (!targets.length) return;
  Dom.disconnectAllBtn.disabled = true;
  await Promise.allSettled(targets.map(serial => disconnectDevice(serial)));
  Dom.disconnectAllBtn.disabled = false;
  addEventLog('info', `Disconnected ${targets.length} device(s)`);
}

async function selectDevice(serial) {
  if (!state.connectedSerials.has(serial)) {
    await connectDevice(serial);
    return;
  }

  state.activeSerial = serial;
  renderDeviceList();

  Dom.deviceLabel.textContent = serial;
  Dom.statusIndicator.className = 'status-badge online';
  Dom.statusIndicator.textContent = 'Connected';
  Dom.screenOverlay.textContent = 'Click to tap | Drag to swipe';

  startLiveStream(serial);
  updateDeviceInfo(serial);
  loadApps(serial);
  updateFooter(serial);
  updateTargetIndicators();
}

/* ── Live screen stream ──────────────────────────────────────────── */

let reconnectAttempts = 0;
const MAX_RECONNECT_ATTEMPTS = 10;
let reconnectTimer = null;

function startLiveStream(serial) {
  stopLiveStream();
  reconnectAttempts = 0;

  state.eventSource = new EventSource(`/api/devices/${serial}/events/stream`);
  state.eventSource.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (data._event === 'disconnected') {
        addEventLog('error', 'Device disconnected -- auto-reconnecting...');
        Dom.statusIndicator.className = 'status-badge error';
        Dom.statusIndicator.textContent = 'Reconnecting...';
        Dom.screenOverlay.textContent = 'Connection lost -- retrying...';
        scheduleReconnect(serial);
        return;
      }
      if (data._event === 'reconnected') {
        addEventLog('info', 'Device reconnected');
        Dom.statusIndicator.className = 'status-badge online';
        Dom.statusIndicator.textContent = 'Connected';
        Dom.screenOverlay.textContent = 'Click to tap | Drag to swipe';
        reconnectAttempts = 0;
        return;
      }
      if (data._event === 'state_update') {
        state.screenSize = {
          w: data.device_context?.screen_bounds?.width || 0,
          h: data.device_context?.screen_bounds?.height || 0,
        };
        // Update grid tiles with battery and current app
        if (state.viewMode === 'grid') {
          updateTileInfo(serial, data.device_context);
        }
      }
    } catch {}
  };

  state.eventSource.onerror = () => {
    if (state.eventSource.readyState === EventSource.CLOSED) {
      addEventLog('error', 'SSE stream disconnected -- retrying...');
      scheduleReconnect(serial);
    }
  };

  startScreenStream(serial);
}

let screenFailed = false;

function showScreenSkeleton() {
  if (Dom.screenStage.querySelector('.screen-skeleton')) return;
  const sk = document.createElement('div');
  sk.className = 'screen-skeleton';
  Dom.screenStage.appendChild(sk);
}

function hideScreenSkeleton() {
  Dom.screenStage.querySelector('.screen-skeleton')?.remove();
}

function startScreenStream(serial) {
  const img = Dom.screen;
  showScreenSkeleton();
  img.onload = () => {
    hideScreenSkeleton();
    state.imgSize = { w: img.naturalWidth || img.width, h: img.naturalHeight || img.height };
    if (screenFailed) {
      screenFailed = false;
      addEventLog('info', 'Screen stream recovered');
      Dom.screenOverlay.textContent = 'Click to tap | Drag to swipe';
    }
  };
  img.onerror = () => {
    if (!screenFailed) {
      screenFailed = true;
      addEventLog('error', 'Screen stream stalled');
      Dom.screenOverlay.textContent = 'Waiting for screen...';
    }
  };
  img.src = `/api/devices/${serial}/stream.mjpeg?_=${Date.now()}`;
}

function stopLiveStream() {
  if (state.eventSource) {
    state.eventSource.close();
    state.eventSource = null;
  }
  if (Dom.screen) {
    Dom.screen.onload = null;
    Dom.screen.onerror = null;
    Dom.screen.src = '';
  }
  hideScreenSkeleton();
  if (reconnectTimer) {
    clearTimeout(reconnectTimer);
    reconnectTimer = null;
  }
}

function scheduleReconnect(serial) {
  if (reconnectAttempts >= MAX_RECONNECT_ATTEMPTS) {
    addEventLog('error', `Reconnect failed after ${MAX_RECONNECT_ATTEMPTS} attempts`);
    Dom.statusIndicator.className = 'status-badge offline';
    Dom.statusIndicator.textContent = 'Disconnected';
    Dom.screenOverlay.textContent = 'Connection lost -- click Connect to retry';
    state.connectedSerials.delete(serial);
    renderDeviceList();
    return;
  }

  reconnectAttempts++;
  const delay = Math.min(1000 * Math.pow(1.5, reconnectAttempts), 15000);
  addEventLog('info', `Reconnect attempt ${reconnectAttempts}/${MAX_RECONNECT_ATTEMPTS} in ${Math.round(delay/1000)}s`);

  if (reconnectTimer) clearTimeout(reconnectTimer);
  reconnectTimer = setTimeout(async () => {
    try {
      const r = await fetch(`/api/devices/reconnect`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ serial }),
      });
      if (r.ok) {
        addEventLog('info', 'Reconnected');
        reconnectAttempts = 0;
        if (!state.connectedSerials.has(serial)) {
          state.connectedSerials.add(serial);
          renderDeviceList();
        }
        startLiveStream(serial);
        updateDeviceInfo(serial);
        Dom.statusIndicator.className = 'status-badge online';
        Dom.statusIndicator.textContent = 'Connected';
        Dom.screenOverlay.textContent = 'Click to tap | Drag to swipe';
      } else {
        addEventLog('error', `Reconnect returned ${r.status} -- retrying...`);
        scheduleReconnect(serial);
      }
    } catch (err) {
      addEventLog('error', `Reconnect failed: ${err.message} -- retrying...`);
      scheduleReconnect(serial);
    }
  }, delay);
}

function showEmptyScreen() {
  Dom.screen.src = '';
  Dom.deviceLabel.textContent = 'No device selected';
  Dom.statusIndicator.className = 'status-badge offline';
  Dom.statusIndicator.textContent = 'Disconnected';
  Dom.screenOverlay.textContent = '';
  Dom.treeRoot.innerHTML = '<div class="empty-state"><p>Select a device to begin</p></div>';
  Dom.appGrid.innerHTML = '';
  Dom.eventLog.innerHTML = '';
}

/* ── Grid view ───────────────────────────────────────────────────── */

function gridSerials() {
  // Show every discovered, deduped device so the grid is useful even before
  // the user clicks Connect — each tile offers Connect inline.
  return dedupedDevices().map(g => g.serial);
}

function connectedPhysicalSerials() {
  return Array.from(state.connectedSerials);
}

function updateGridBadge() {
  const count = state.connectedSerials.size;
  Dom.gridBadge.textContent = count;
  updateTargetIndicators();
}

/* ── Fullscreen ─────────────────────────────────────────────────────
 * Puts the main window (screen view + controls) into native fullscreen
 * so an executing task is easier to watch. Only available once at least
 * one device is connected.
 */
function isFullscreen() {
  return !!(document.fullscreenElement || document.webkitFullscreenElement);
}

function toggleFullscreen() {
  if (isFullscreen()) {
    (document.exitFullscreen || document.webkitExitFullscreen)?.call(document);
    return;
  }
  if (state.connectedSerials.size === 0) {
    showToast('Connect a device first', 'info');
    return;
  }
  const el = Dom.main;
  const req = el.requestFullscreen || el.webkitRequestFullscreen;
  if (req) {
    Promise.resolve(req.call(el)).catch(() =>
      showToast('Fullscreen not available in this browser', 'error'));
  } else {
    showToast('Fullscreen not supported in this browser', 'error');
  }
}

function updateFullscreenBtn() {
  const btn = Dom.viewFullscreenBtn;
  if (!btn) return;
  const fs = isFullscreen();
  const hasDevice = state.connectedSerials.size > 0;
  // While in fullscreen keep the button live so the user can exit it.
  btn.disabled = !hasDevice && !fs;
  btn.classList.toggle('is-fullscreen', fs);
  const label = btn.querySelector('.fs-label');
  if (label) label.textContent = fs ? 'Exit Fullscreen' : 'Fullscreen';
  btn.title = fs
    ? 'Exit fullscreen (F or Esc)'
    : (hasDevice ? 'Fullscreen (F)' : 'Fullscreen (F) — connect a device to enable');
}

const deviceSizes = {};
const deviceTileInfo = {}; // serial -> { battery, app }

function updateTileInfo(serial, ctx) {
  if (!ctx) return;
  const tile = Dom.gridView.querySelector(`.grid-tile[data-serial="${cssEscape(serial)}"]`);
  if (!tile) return;
  const info = tile.querySelector('.tile-info');
  if (!info) return;
  // Battery/app are best-effort — a 0 or empty value means "unknown right now",
  // so keep the last good reading rather than flashing 0%/blank on every poll.
  const prev = deviceTileInfo[serial] || {};
  const battery = ctx.battery || prev.battery || null;
  const app = ctx.current_app || prev.app || '';
  deviceTileInfo[serial] = { battery, app };
  const shortApp = app.includes('.') ? app.split('.').pop() : app;
  info.innerHTML = `
    <span class="battery">🔋 ${battery != null ? battery + '%' : '--'}</span>
    <span class="app-name" title="${app}">${shortApp}</span>
  `;
}

function setViewMode(mode) {
  if (state.viewMode === mode) return;
  state.viewMode = mode;

  Dom.viewSingleBtn.classList.toggle('active', mode === 'single');
  Dom.viewGridBtn.classList.toggle('active', mode === 'grid');

  if (mode === 'grid') {
    Dom.singleView.style.display = 'none';
    Dom.gridView.style.display = 'grid';
    renderGridView();
    Dom.deviceLabel.textContent = state.activeSerial
      ? `Focus: ${state.activeSerial}  |  Grid -- commands run on all connected devices`
      : 'Grid view -- connect devices to broadcast';
  } else {
    Dom.singleView.style.display = 'flex';
    Dom.gridView.style.display = 'none';
    Dom.deviceLabel.textContent = state.activeSerial || 'No device selected';
    stopGridStreams();
    if (state.activeSerial) {
      startScreenStream(state.activeSerial);
    }
  }
  updateTargetIndicators();
}

function renderGridView() {
  const serials = gridSerials();
  if (!serials.length) {
    Dom.gridView.innerHTML = `<div class="empty-state"><p>No ADB devices discovered -- connect one via USB or TCP, then refresh</p></div>`;
    return;
  }

  Dom.gridView.querySelector('.empty-state')?.remove();

  const existing = new Set(
    Array.from(Dom.gridView.querySelectorAll('.grid-tile')).map(el => el.dataset.serial)
  );
  const wanted = new Set(serials);

  // Remove tiles for devices no longer discovered.
  existing.forEach(serial => {
    if (!wanted.has(serial)) {
      stopTileState(serial);
      const el = Dom.gridView.querySelector(`.grid-tile[data-serial="${cssEscape(serial)}"]`);
      if (el) { el.querySelector('img').src = ''; el.remove(); }
    }
  });

  const groups = dedupedDevices();
  serials.forEach(serial => {
    const grp = groups.find(g => g.serial === serial) || { kind: '', state: '' };
    const connected = state.connectedSerials.has(serial);
    const connecting = state.connectingSerials.has(serial);

    let tile = Dom.gridView.querySelector(`.grid-tile[data-serial="${cssEscape(serial)}"]`);
    if (tile) {
      // Update the live data attributes / connect button state in place.
      tile.querySelector('.tile-status').textContent = connected ? 'Live' : 'Offline';
      tile.querySelector('.tile-status').classList.toggle('offline', !connected);
      const btn = tile.querySelector('.tile-connect');
      if (btn) {
        btn.textContent = connecting ? 'Connecting...' : (connected ? 'Disconnect' : 'Connect');
        btn.disabled = connecting;
      }
      // (Re)start the stream if connected and not already streaming.
      const img = tile.querySelector('img');
      if (connected && !img.src) {
        img.src = `/api/devices/${serial}/stream.mjpeg?_=${Date.now()}`;
      } else if (!connected && img.src) {
        img.src = '';
        const sk = document.createElement('div');
        sk.className = 'screen-skeleton';
        tile.querySelector('.tile-screen')?.appendChild(sk);
      }
      if (connected) startTileState(serial); else stopTileState(serial);
      return;
    }

    // New tile.
    tile = document.createElement('div');
    tile.className = 'grid-tile';
    tile.dataset.serial = serial;
    const info = deviceTileInfo[serial] || { battery: null, app: '' };
    const statusCls = connected ? '' : 'offline';
    const statusTxt = connected ? 'Live' : 'Offline';
    const btnTxt = connecting ? 'Connecting...' : (connected ? 'Disconnect' : 'Connect');
    const infoBattery = info.battery != null ? info.battery + '%' : '--';
    const infoApp = info.app && info.app.includes('.') ? info.app.split('.').pop() : (info.app || '');
    tile.innerHTML = `
      <div class="tile-header">
        <span class="tile-status ${statusCls}">${statusTxt}</span>
        <span class="tile-serial" title="${serial}">${serial}</span>
        <button class="tile-connect"${connecting ? ' disabled' : ''}>${btnTxt}</button>
        <button class="tile-focus">Focus</button>
      </div>
      <div class="tile-screen">
        ${connected ? '<div class="screen-skeleton"></div>' : '<div class="tile-placeholder">Not connected</div>'}
        <img alt="Device screen"${connected ? '' : ' style="display:none"'}>
      </div>
      <div class="tile-info">
        <span class="battery">🔋 ${infoBattery}</span>
        <span class="app-name" title="${info.app}">${infoApp}</span>
      </div>
    `;

    const img = tile.querySelector('img');
    const skeleton = tile.querySelector('.screen-skeleton');

    tile.querySelector('.tile-focus').addEventListener('click', (e) => {
      e.stopPropagation();
      setViewMode('single');
      selectDevice(serial);
    });
    tile.querySelector('.tile-connect').addEventListener('click', async (e) => {
      e.stopPropagation();
      if (state.connectedSerials.has(serial)) {
        await disconnectDevice(serial);
      } else {
        await connectDevice(serial, { focus: false });
      }
    });
    img.addEventListener('load', () => {
      if (skeleton) skeleton.remove();
    });
    img.addEventListener('click', (e) => gridTileTap(serial, img, e));
    Dom.gridView.appendChild(tile);

    if (connected) {
      img.src = `/api/devices/${serial}/stream.mjpeg?_=${Date.now()}`;
      ensureDeviceSize(serial);
      startTileState(serial);
    }
  });

  updateTargetIndicators();
}

function cssEscape(s) {
  return window.CSS && CSS.escape ? CSS.escape(s) : s.replace(/["\\]/g, '\\$&');
}

function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

// The single-view SSE only feeds the active device's tile, so in grid view each
// connected tile gets its own lightweight state subscription for battery + app.
const gridStateSources = {}; // serial -> EventSource

function startTileState(serial) {
  if (gridStateSources[serial]) return;
  const es = new EventSource(`/api/devices/${serial}/events/stream`);
  es.onmessage = (ev) => {
    try {
      const data = JSON.parse(ev.data);
      if (data._event === 'state_update') updateTileInfo(serial, data.device_context);
    } catch {}
  };
  gridStateSources[serial] = es;
}

function stopTileState(serial) {
  const es = gridStateSources[serial];
  if (es) { es.close(); delete gridStateSources[serial]; }
}

function stopGridStreams() {
  Object.keys(gridStateSources).forEach(stopTileState);
  Dom.gridView.querySelectorAll('.grid-tile img').forEach(img => { img.src = ''; });
  Dom.gridView.innerHTML = '';
}

async function ensureDeviceSize(serial) {
  if (deviceSizes[serial]) return;
  try {
    const data = await api.get(`/api/devices/${serial}/state`);
    const b = data.device_context?.screen_bounds;
    if (b?.width && b?.height) deviceSizes[serial] = { w: b.width, h: b.height };
  } catch {}
}

// The device screen is shown with object-fit:contain, so the rendered image is
// letterboxed inside the <img> box. Map a page click to device pixels against
// the *rendered* image rectangle (not the padded box) so taps stay accurate no
// matter how the tile is sized. Clicks in the letterbox bars are clamped to the
// screen edge rather than mapping to out-of-range coordinates.
function mapClickToDevice(img, clientX, clientY, devW, devH) {
  const rect = img.getBoundingClientRect();
  const natW = img.naturalWidth || rect.width;
  const natH = img.naturalHeight || rect.height;
  const scale = Math.min(rect.width / natW, rect.height / natH) || 1;
  const dispW = natW * scale;
  const dispH = natH * scale;
  const offX = rect.left + (rect.width - dispW) / 2;
  const offY = rect.top + (rect.height - dispH) / 2;
  const fx = Math.min(1, Math.max(0, dispW ? (clientX - offX) / dispW : 0));
  const fy = Math.min(1, Math.max(0, dispH ? (clientY - offY) / dispH : 0));
  return { x: Math.round(fx * devW), y: Math.round(fy * devH) };
}

async function gridTileTap(serial, img, e) {
  const rect = img.getBoundingClientRect();
  const size = deviceSizes[serial] || { w: img.naturalWidth || rect.width, h: img.naturalHeight || rect.height };
  const { x, y } = mapClickToDevice(img, e.clientX, e.clientY, size.w, size.h);

  const wrap = img.closest('.tile-screen');
  if (wrap) {
    const flash = document.createElement('div');
    flash.className = 'tile-flash';
    flash.style.left = `${e.clientX - rect.left}px`;
    flash.style.top = `${e.clientY - rect.top}px`;
    wrap.appendChild(flash);
    setTimeout(() => flash.remove(), 600);
  }

  addEventLog('action', `tap(${x}, ${y}) on ${serial}`);
  try {
    await api.post(`/api/devices/${serial}/tap`, { x, y });
  } catch (err) {
    addEventLog('error', `tap on ${serial} failed: ${err.message}`);
  }
}

/* ── Coordinate mapping ──────────────────────────────────────────── */

function screenToDevice(clientX, clientY) {
  // Map against the rendered (letterbox-aware) image rect and scale to real
  // device pixels. Falls back to the image's own size, then the rect, when the
  // device bounds are not yet known from the state stream.
  const rect = Dom.screen.getBoundingClientRect();
  const devW = state.screenSize.w || state.imgSize.w || rect.width;
  const devH = state.screenSize.h || state.imgSize.h || rect.height;
  return mapClickToDevice(Dom.screen, clientX, clientY, devW, devH);
}

function showRipple(clientX, clientY) {
  const rect = Dom.screen.getBoundingClientRect();
  const ripple = Dom.clickRipple.cloneNode(true);
  ripple.style.left = `${clientX - rect.left}px`;
  ripple.style.top = `${clientY - rect.top}px`;
  ripple.style.display = 'block';
  Dom.screenStage.appendChild(ripple);
  setTimeout(() => ripple.remove(), 700);
}

/* ── Screen click/drag handlers ──────────────────────────────────── */

Dom.screen.addEventListener('click', async (e) => {
  if (!state.activeSerial || state.screenMode !== 'tap') return;
  const { x, y } = screenToDevice(e.clientX, e.clientY);
  showRipple(e.clientX, e.clientY);
  addEventLog('action', `tap(${x}, ${y})`);
  try {
    await api.post(`/api/devices/${state.activeSerial}/tap`, { x, y });
  } catch (err) {
    addEventLog('error', `tap failed: ${err.message}`);
  }
});

let dragStart = null;
Dom.screen.addEventListener('mousedown', (e) => {
  if (state.screenMode === 'swipe') {
    dragStart = screenToDevice(e.clientX, e.clientY);
  }
});
Dom.screen.addEventListener('mouseup', async (e) => {
  if (state.screenMode === 'swipe' && dragStart) {
    const end = screenToDevice(e.clientX, e.clientY);
    const dx = end.x - dragStart.x;
    const dy = end.y - dragStart.y;
    if (Math.abs(dx) > 10 || Math.abs(dy) > 10) {
      addEventLog('action', `swipe(${dragStart.x},${dragStart.y} -> ${end.x},${end.y})`);
      try {
        await api.post(`/api/devices/${state.activeSerial}/swipe`, {
          x1: dragStart.x, y1: dragStart.y,
          x2: end.x, y2: end.y,
          duration_ms: 300,
        });
      } catch (err) {
        addEventLog('error', `swipe failed: ${err.message}`);
      }
    }
    dragStart = null;
  }
});

/* ── Control bar ─────────────────────────────────────────────────── */

Dom.modeBtns.forEach(btn => {
  btn.addEventListener('click', () => {
    Dom.modeBtns.forEach(b => b.classList.remove('active'));
    btn.classList.add('active');
    state.screenMode = btn.dataset.mode;
    Dom.screenOverlay.textContent = {
      tap: 'Click to tap | Drag to swipe',
      swipe: 'Click-drag on screen to swipe',
    }[state.screenMode] || '';
  });
});

/* ── Task runner ──────────────────────────────────────────────────── */

function cleanAgentLine(line) {
  let s = line.replace(/\x1b\[[0-9;?]*[A-Za-z]/g, '').replace(/\x1b\][^\x07]*\x07/g, '');
  if (s.includes('\r')) s = s.split('\r').pop();
  return s.replace(/[\x00-\x08\x0b\x0c\x0e-\x1f]/g, '').trimEnd();
}

let runController = null;

function switchToRunTab() {
  const tab = document.querySelector('.tab[data-pane="pane-run"]');
  if (tab && !tab.classList.contains('active')) tab.click();
}

function makeJobBlock(serial) {
  const job = document.createElement('div');
  job.className = 'run-job';
  job.innerHTML = `
    <div class="run-job-head">
      <span class="run-job-serial">${serial}</span>
      <span class="run-job-status running">running</span>
    </div>
    <div class="run-job-out"></div>`;
  Dom.runConsole.appendChild(job);
  Dom.runConsole.scrollTop = Dom.runConsole.scrollHeight;
  return {
    setStatus(cls, txt) {
      const s = job.querySelector('.run-job-status');
      s.className = `run-job-status ${cls}`;
      s.textContent = txt;
    },
    write(text) {
      const out = job.querySelector('.run-job-out');
      out.textContent += (out.textContent ? '\n' : '') + text;
      Dom.runConsole.scrollTop = Dom.runConsole.scrollHeight;
    },
  };
}

async function streamOneTask(serial, task, opts, job, signal) {
  const res = await fetch(`/api/devices/${serial}/run-stream`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ text: task, reasoning: opts.reasoning, vision: opts.vision, steps: opts.steps }),
    signal,
  });
  if (!res.ok || !res.body) throw new Error(`HTTP ${res.status}`);

  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '', exit = 0;
  const flush = (line) => {
    const m = line.match(/^__DONE__ (-?\d+)/);
    if (m) { exit = parseInt(m[1], 10); return; }
    const clean = cleanAgentLine(line);
    if (clean) job.write(clean);
  };
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      flush(buf.slice(0, idx));
      buf = buf.slice(idx + 1);
    }
  }
  if (buf) flush(buf);
  return exit;
}

async function runRoutineOnDevice(serial, tasks, opts, signal) {
  const job = makeJobBlock(serial);
  try {
    for (let i = 0; i < tasks.length; i++) {
      if (tasks.length > 1) job.write(`-- Task ${i + 1}/${tasks.length}: ${tasks[i]}`);
      const exit = await streamOneTask(serial, tasks[i], opts, job, signal);
      if (exit !== 0) {
        job.setStatus('fail', `failed (exit ${exit})`);
        addEventLog('error', `Task failed on ${serial} (exit ${exit})`);
        return false;
      }
    }
    job.setStatus('ok', 'done');
    addEventLog('info', `Routine complete on ${serial}`);
    return true;
  } catch (err) {
    if (signal.aborted) {
      job.setStatus('fail', 'stopped');
      job.write('Stopped by user');
    } else {
      job.setStatus('fail', 'error');
      job.write(`error: ${err.message}`);
      addEventLog('error', `Run error on ${serial}: ${err.message}`);
    }
    return false;
  }
}

async function runTasks(tasks, targets, opts) {
  if (!tasks.length || !targets.length) return;
  switchToRunTab();

  runController = new AbortController();
  Dom.runGo.style.display = 'none';
  Dom.runStop.style.display = '';
  Dom.sendBtn.disabled = true;

  addEventLog('action', `Running ${tasks.length} task${tasks.length !== 1 ? 's' : ''} on ${targets.length} device${targets.length !== 1 ? 's' : ''}`);

  try {
    await Promise.allSettled(
      targets.map(serial => runRoutineOnDevice(serial, tasks, opts, runController.signal))
    );
  } finally {
    runController = null;
    Dom.runGo.style.display = '';
    Dom.runStop.style.display = 'none';
    Dom.sendBtn.disabled = false;
  }
}

function currentRunTargets() {
  if (state.viewMode === 'grid') return connectedPhysicalSerials();
  return state.activeSerial ? [state.activeSerial] : [];
}

function updateTargetIndicators() {
  const grid = state.viewMode === 'grid';
  const targets = currentRunTargets();

  let label;
  if (grid) {
    label = targets.length
      ? `Grid -- all ${targets.length} device${targets.length !== 1 ? 's' : ''}`
      : 'Grid -- no devices connected';
  } else {
    label = state.activeSerial ? `Single -- ${state.activeSerial}` : 'Single -- no device selected';
  }

  if (Dom.runTargetLabel) Dom.runTargetLabel.textContent = label;
  if (Dom.targetHint) {
    Dom.targetHint.textContent = grid
      ? `-> all ${targets.length} device${targets.length !== 1 ? 's' : ''}`
      : (state.activeSerial ? `-> ${state.activeSerial}` : '-> select a device');
  }
  const banner = document.getElementById('run-target');
  if (banner) banner.classList.toggle('broadcast', grid && targets.length > 0);

  updateFullscreenBtn();

  if (Dom.deviceLabel && grid) {
    Dom.deviceLabel.textContent = targets.length
      ? `Grid view -- commands run on all ${targets.length} devices`
      : 'Grid view -- connect devices to broadcast';
  }
}

function currentRunOpts() {
  return {
    reasoning: Dom.runReasoning.checked,
    vision: Dom.runVision.checked,
    steps: parseInt(Dom.runSteps.value, 10) || 0,
  };
}

Dom.runGo.addEventListener('click', () => {
  const tasks = Dom.runTasks.value.split('\n').map(t => t.trim()).filter(Boolean);
  if (!tasks.length) { showToast('Enter at least one task', 'info'); return; }
  const targets = currentRunTargets();
  if (!targets.length) { showToast('Select or connect a device first', 'error'); return; }
  runTasks(tasks, targets, currentRunOpts());
});

Dom.runStop.addEventListener('click', () => {
  if (runController) { runController.abort(); addEventLog('info', 'Stopping run...'); }
});

Dom.runClear.addEventListener('click', () => { Dom.runConsole.innerHTML = ''; });

Dom.sendBtn.addEventListener('click', () => {
  const text = Dom.commandInput.value.trim();
  if (!text) return;
  const targets = currentRunTargets();
  if (!targets.length) {
    showToast(state.viewMode === 'grid' ? 'Connect at least one device' : 'Select a device first', 'error');
    return;
  }
  Dom.commandInput.value = '';
  runTasks([text], targets, currentRunOpts());
});

Dom.clearBtn.addEventListener('click', () => {
  Dom.commandInput.value = '';
});

Dom.commandInput.addEventListener('keydown', (e) => {
  if (e.key === 'Enter') Dom.sendBtn.click();
});

document.querySelectorAll('.key-btn').forEach(btn => {
  btn.addEventListener('click', async () => {
    const targets = currentRunTargets();
    if (!targets.length) return;
    const button = btn.dataset.button;
    const label = targets.length === 1 ? button : `${button} -> all ${targets.length} devices`;
    addEventLog('action', `button: ${label}`);
    const results = await Promise.allSettled(
      targets.map(serial =>
        api.post(`/api/devices/${serial}/button`, { button }).then(() => serial, () => null)
      )
    );
    const ok = results.filter(r => r.status === 'fulfilled' && r.value).length;
    if (ok < targets.length) {
      addEventLog('error', `button ${button}: ${ok}/${targets.length} succeeded`);
    }
  });
});

/* ── Tabs ──────────────────────────────────────────────────────────── */

Dom.tabs.forEach(tab => {
  tab.addEventListener('click', () => {
    Dom.tabs.forEach(t => t.classList.remove('active'));
    Dom.panes.forEach(p => p.classList.remove('active'));
    tab.classList.add('active');
    document.getElementById(tab.dataset.pane).classList.add('active');
    setTimeout(onTabChange, 50);
  });
});

// Refresh a pane's data when it becomes visible. Tree/Apps/Config also load on
// device-select, but re-fetching on tab-open keeps them current; Logs is only
// loaded here.
function onTabChange() {
  const active = document.querySelector('.tab.active')?.dataset.pane;
  if (active === 'pane-logs') {
    loadLogs();
  } else if (active === 'pane-tree' && state.activeSerial) {
    loadTree(state.activeSerial);
  } else if (active === 'pane-apps' && state.activeSerial) {
    loadApps(state.activeSerial);
  }
}

/* ── Logs viewer ─────────────────────────────────────────────────── */

async function loadLogs() {
  const scroll = document.getElementById('logs-scroll');
  const countEl = document.getElementById('logs-count');
  if (!scroll) return;
  const category = document.getElementById('logs-category')?.value || '';
  const level = document.getElementById('logs-level')?.value || '';
  try {
    const params = new URLSearchParams({ limit: '300' });
    if (category) params.set('category', category);
    if (level) params.set('level', level);
    const data = await api.get(`/api/logs?${params}`);
    const entries = data.entries || [];

    // Populate the category filter once from the server's known categories.
    const catSel = document.getElementById('logs-category');
    if (catSel && catSel.options.length <= 1 && Array.isArray(data.categories)) {
      catSel.insertAdjacentHTML('beforeend',
        data.categories.map(c => `<option value="${c}">${c}</option>`).join(''));
      catSel.value = category;
    }

    if (countEl) countEl.textContent = `${data.total ?? entries.length} entries`;
    if (!entries.length) {
      scroll.innerHTML = `<div class="empty-state" style="padding:20px"><p>No log entries.</p></div>`;
      return;
    }
    scroll.innerHTML = entries.map(e => {
      const t = new Date(e.ts * 1000).toLocaleTimeString();
      const lvl = (e.level || 'INFO').toUpperCase();
      const cat = e.category || '';
      const who = e.serial ? `<span class="log-serial">${escapeHtml(e.serial)}</span>` : '';
      return `<div class="log-entry">
        <span class="log-ts">${t}</span>
        <span class="log-lvl lvl-${lvl}">${escapeHtml(lvl)}</span>
        <span class="log-cat cat-${escapeHtml(cat)}">${escapeHtml(cat)}</span>${who}
        <span class="log-msg">${escapeHtml(e.message || '')}</span>
      </div>`;
    }).join('');
  } catch (err) {
    scroll.innerHTML = `<div class="empty-state" style="padding:20px"><p>Logs unavailable: ${escapeHtml(err.message)}</p></div>`;
  }
}

document.getElementById('logs-category')?.addEventListener('change', loadLogs);
document.getElementById('logs-level')?.addEventListener('change', loadLogs);
document.getElementById('logs-clear')?.addEventListener('click', () => {
  const scroll = document.getElementById('logs-scroll');
  if (scroll) scroll.innerHTML = `<div class="empty-state" style="padding:20px"><p>Cleared. Reopen the tab to reload.</p></div>`;
  const countEl = document.getElementById('logs-count');
  if (countEl) countEl.textContent = '0 entries';
});

/* ── UI Tree explorer ────────────────────────────────────────────── */

async function loadTree(serial) {
  try {
    const data = await api.get(`/api/devices/${serial}/state`);
    if (data.a11y_error) {
      Dom.treeRoot.innerHTML = `<div class="empty-state" style="padding:24px 16px">
        <p>${escapeHtml(data.a11y_error)}</p>
        <p style="font-size:11px;margin:8px 0 14px;color:var(--text-muted)">
          The UI tree, element info and app list need the Mobilerun accessibility
          service. Try re-binding it, or enable it manually in Settings ->
          Accessibility -> Mobilerun Portal.
        </p>
        <button id="fix-a11y-btn" class="btn btn-primary">Enable Accessibility</button></div>`;
      const btn = document.getElementById('fix-a11y-btn');
      btn?.addEventListener('click', async () => {
        btn.disabled = true; btn.textContent = 'Enabling...';
        try {
          const r = await api.post(`/api/devices/${serial}/enable-a11y`, {});
          addEventLog('info', `Accessibility ${r.status === 'ok' ? 'enabled' : 'rebind attempted'}`);
          setTimeout(() => loadTree(serial), 800);
        } catch (err) {
          addEventLog('error', `Enable accessibility failed: ${err.message}`);
          btn.disabled = false; btn.textContent = 'Enable Accessibility';
        }
      });
      return;
    }
    const tree = data.a11y_tree || {};
    if (!tree.className && !(tree.children || []).length) {
      Dom.treeRoot.innerHTML = `<div class="empty-state"><p>No UI tree available for this screen</p></div>`;
      return;
    }
    Dom.treeRoot.innerHTML = renderTreeNodes(tree);
    addToggleListeners();
  } catch (err) {
    Dom.treeRoot.innerHTML = `<div class="empty-state"><p>Tree unavailable: ${err.message}</p></div>`;
  }
}

function renderTreeNodes(node, depth = 0) {
  if (!node || typeof node !== 'object') return '';
  const cls = node.className || '';
  const text = node.text || '';
  const bounds = node.boundsInScreen || {};
  const boundsStr = bounds ? `[${bounds.left||0},${bounds.top||0} ${bounds.right||0}x${bounds.bottom||0}]` : '';
  const children = node.children || [];
  const hasChildren = children.length > 0;
  const clickable = node.clickable || node.longClickable ? 'clickable' : '';
  const tag = node.resourceId ? node.resourceId.split('/').pop() : (node.packageName || '');

  let label = cls.replace(/^android\.widget\./, '');
  if (text) label += ` "${text.substring(0, 30)}"`;
  if (boundsStr) label += ` ${boundsStr}`;

  const childHtml = hasChildren
    ? `<div class="children">${children.map(c => renderTreeNodes(c, depth + 1)).join('')}</div>`
    : '';

  const toggle = hasChildren ? `<span class="toggle">&#9654;</span>` : '<span class="toggle"></span>';
  const tagHtml = tag ? `<span class="tag">${tag}</span>` : '';
  const clickableHtml = clickable ? `<span class="tag" style="background:rgba(52,211,153,0.15);color:#34d399">click</span>` : '';

  return `
    <div class="tree-node" data-depth="${depth}">
      <div class="node-header">
        ${toggle}
        ${tagHtml}
        ${clickableHtml}
        <span class="node-text"><span class="highlight">${label}</span></span>
      </div>
      ${childHtml}
    </div>
  `;
}

function addToggleListeners() {
  Dom.treeRoot.querySelectorAll('.node-header').forEach(hdr => {
    hdr.addEventListener('click', () => {
      const node = hdr.closest('.tree-node');
      node.classList.toggle('expanded');
      const toggle = hdr.querySelector('.toggle');
      if (toggle) toggle.textContent = node.classList.contains('expanded') ? '&#9660;' : '&#9654;';
    });
  });

  Dom.treeRoot.querySelectorAll('.node-header').forEach(hdr => {
    hdr.addEventListener('dblclick', async () => {
      if (!state.activeSerial) return;
      const text = hdr.querySelector('.node-text')?.textContent || '';
      const match = text.match(/\[(\d+),(\d+) (\d+)x(\d+)\]/);
      if (match) {
        const x = Math.round((parseInt(match[1]) + parseInt(match[3])) / 2);
        const y = Math.round((parseInt(match[2]) + parseInt(match[4])) / 2);
        addEventLog('action', `tree-tap(${x}, ${y})`);
        try {
          await api.post(`/api/devices/${state.activeSerial}/tap`, { x, y });
        } catch (err) {
          addEventLog('error', `tree-tap failed: ${err.message}`);
        }
      }
    });
  });
}

/* ── App launcher ────────────────────────────────────────────────── */

async function loadApps(serial) {
  try {
    const data = await api.get(`/api/devices/${serial}/apps`);
    const apps = data.apps || [];
    Dom.appGrid.innerHTML = apps.map(a => `
      <div class="app-item" data-package="${a.package}">
        <div class="icon">&#128241;</div>
        <div class="name">${a.label || a.package}</div>
      </div>
    `).join('');

    Dom.appGrid.querySelectorAll('.app-item').forEach(el => {
      el.addEventListener('click', async () => {
        const pkg = el.dataset.package;
        addEventLog('action', `open-app: ${pkg}`);
        try {
          await api.post(`/api/devices/${serial}/open-app`, { package: pkg });
        } catch (err) {
          addEventLog('error', `open-app failed: ${err.message}`);
        }
      });
    });
  } catch (err) {
    Dom.appGrid.innerHTML = `<div class="empty-state"><p>Apps unavailable: ${err.message}</p></div>`;
  }
}

/* ── Event log ───────────────────────────────────────────────────── */

function addEventLog(type, msg) {
  const ts = new Date().toLocaleTimeString();
  const entry = { ts, type, msg };
  state.eventBuf.unshift(entry);
  if (state.eventBuf.length > 200) state.eventBuf.pop();

  const el = document.createElement('div');
  el.className = 'event-entry';
  el.innerHTML = `<span class="ts">${ts}</span><span class="msg">${msg}</span>`;
  Dom.eventLog.prepend(el);

  while (Dom.eventLog.children.length > 200) {
    Dom.eventLog.lastChild.remove();
  }
}

/* ── Clipboard ───────────────────────────────────────────────────── */

Dom.clipGet.addEventListener('click', async () => {
  if (!state.activeSerial) return;
  try {
    const data = await api.get(`/api/devices/${state.activeSerial}/clipboard`);
    Dom.clipText.value = data.clipboard || '';
    addEventLog('info', 'Clipboard fetched');
  } catch (err) {
    addEventLog('error', `clipboard get failed: ${err.message}`);
  }
});

Dom.clipSet.addEventListener('click', async () => {
  if (!state.activeSerial) return;
  const text = Dom.clipText.value;
  if (!text) return;
  try {
    await api.post(`/api/devices/${state.activeSerial}/clipboard`, { text });
    addEventLog('info', 'Clipboard set');
  } catch (err) {
    addEventLog('error', `clipboard set failed: ${err.message}`);
  }
});

/* ── Device info & footer ────────────────────────────────────────── */

async function updateDeviceInfo(serial) {
  try {
    const info = await api.get(`/api/devices/${serial}/info`);
    Dom.footerModel.textContent = info.model || '--';
    Dom.footerAndroid.textContent = `Android ${info.android || '--'}`;
    Dom.footerPortal.textContent = `Portal v${info.portal_version || '--'}`;
  } catch {}
}

async function updateFooter(serial) {
  loadTree(serial);
}

/* ── Toast notifications ────────────────────────────────────────── */

let toastTimer = null;
function showToast(msg, type = 'info') {
  const existing = document.getElementById('toast');
  if (existing) existing.remove();

  const el = document.createElement('div');
  el.id = 'toast';
  el.className = type;
  el.textContent = msg;
  document.body.appendChild(el);

  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.style.opacity = '0'; setTimeout(() => el.remove(), 300); }, 3000);
}

/* ── Init ────────────────────────────────────────────────────────── */

Dom.refreshBtn.addEventListener('click', refreshDevices);
Dom.connectAllBtn.addEventListener('click', connectAllDevices);
Dom.disconnectAllBtn.addEventListener('click', disconnectAllDevices);
Dom.viewSingleBtn.addEventListener('click', () => setViewMode('single'));
Dom.viewGridBtn.addEventListener('click', () => setViewMode('grid'));
Dom.viewFullscreenBtn.addEventListener('click', toggleFullscreen);
document.addEventListener('fullscreenchange', updateFullscreenBtn);
document.addEventListener('webkitfullscreenchange', updateFullscreenBtn);

Dom.autoConnect.addEventListener('change', () => {
  state.autoConnect = Dom.autoConnect.checked;
  if (state.autoConnect) {
    autoConnectDevices();
  }
});

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'r' && !e.target.closest('input,textarea')) {
    e.preventDefault();
    refreshDevices();
  }
  // "F" toggles fullscreen (ignored while typing in a field/modifier held).
  if ((e.key === 'f' || e.key === 'F') && !e.ctrlKey && !e.metaKey && !e.altKey
      && !e.target.closest('input,textarea,select')) {
    e.preventDefault();
    toggleFullscreen();
  }
});

setInterval(refreshDevices, 3000);
refreshDevices();
showEmptyScreen();
updateTargetIndicators();

/* ── Config Panel ───────────────────────────────────────────── */

let providerMeta = null;

async function loadProviderMeta() {
  try {
    const data = await api.get('/api/config/providers');
    providerMeta = data.providers;
  } catch {
    providerMeta = {};
  }
}

function renderModelOptions(provider) {
  const sel = $('#cfg-model');
  sel.innerHTML = '';
  const meta = providerMeta?.[provider];
  const models = meta?.models || [];
  if (!models.length) {
    sel.innerHTML = '<option value="">(free-text)</option>';
    $('#cfg-model-row').style.display = '';
    return;
  }
  models.forEach(m => {
    const opt = document.createElement('option');
    opt.value = m;
    opt.textContent = m;
    sel.appendChild(opt);
  });
  $('#cfg-model-row').style.display = '';
}

function renderAuthOptions(provider) {
  const sel = $('#cfg-auth-mode');
  sel.innerHTML = '';
  const meta = providerMeta?.[provider];
  const modes = meta?.auth_modes || [];
  if (!modes.length) {
    sel.innerHTML = '<option value="">--</option>';
    $('#cfg-auth-row').style.display = 'none';
    return;
  }
  modes.forEach(m => {
    const opt = document.createElement('option');
    opt.value = m;
    opt.textContent = m === 'api_key' ? 'API Key' : m === 'oauth' ? 'OAuth' : m === 'auto' ? 'Auto-detect' : m;
    sel.appendChild(opt);
  });
  $('#cfg-auth-row').style.display = '';
}

$('#cfg-provider').addEventListener('change', () => {
  const p = $('#cfg-provider').value;
  if (!p) {
    ['cfg-model-row', 'cfg-auth-row', 'cfg-key-row', 'cfg-url-row'].forEach(id => {
      $('#' + id).style.display = 'none';
    });
    return;
  }
  renderModelOptions(p);
  renderAuthOptions(p);
  const meta = providerMeta?.[p];
  const needsKey = meta?.auth_modes?.includes('api_key');
  $('#cfg-key-row').style.display = needsKey ? '' : 'none';
  const supportsUrl = ['openai_like', 'ollama'].includes(p);
  $('#cfg-url-row').style.display = supportsUrl ? '' : 'none';
});

$('#cfg-tracing-provider').addEventListener('change', () => {
  $('#cfg-langfuse-fields').style.display =
    $('#cfg-tracing-provider').value === 'langfuse' ? '' : 'none';
});

function setCfgStatus(id, msg, ok) {
  const el = $('#' + id);
  el.textContent = msg;
  el.className = 'cfg-status' + (ok !== undefined ? (ok ? ' ok' : ' err') : '');
  if (ok !== undefined) {
    setTimeout(() => { el.textContent = ''; el.className = 'cfg-status'; }, 4000);
  }
}

async function loadConfig() {
  $('#config-loading').style.display = '';
  $('#config-form').style.display = 'none';
  try {
    const config = await api.get('/api/config');

    const mgr = config.llm_profiles?.manager || {};
    const prov = mgr.provider_family || '';
    const providerKey = prov.toLowerCase().replace(/ /g, '_');

    if (providerKey) {
      $('#cfg-provider').value = providerKey;
      $('#cfg-provider').dispatchEvent(new Event('change'));
      const modelVal = mgr.model || '';
      if (modelVal) {
        const modelSel = $('#cfg-model');
        if (modelSel.querySelector(`option[value="${modelVal}"]`)) {
          modelSel.value = modelVal;
        } else {
          const opt = document.createElement('option');
          opt.value = modelVal;
          opt.textContent = modelVal;
          modelSel.appendChild(opt);
          modelSel.value = modelVal;
        }
      }
      $('#cfg-auth-mode').value = mgr.auth_mode || '';
      $('#cfg-api-key').value = mgr.api_key || '';
      $('#cfg-base-url').value = mgr.base_url || '';
    }

    const agent = config.agent || {};
    $('#cfg-max-steps').value = agent.max_steps || 15;
    $('#cfg-reasoning').checked = !!agent.reasoning;
    $('#cfg-streaming').checked = agent.streaming !== false;
    $('#cfg-vision-executor').checked = agent.executor?.vision || false;
    $('#cfg-vision-manager').checked = agent.manager?.vision || false;

    const device = config.device || {};
    $('#cfg-serial').value = device.serial || '';
    $('#cfg-use-tcp').checked = !!device.use_tcp;
    $('#cfg-auto-setup').checked = device.auto_setup !== false;

    const log = config.logging || {};
    $('#cfg-debug').checked = !!log.debug;
    $('#cfg-trajectory-gifs').checked = log.trajectory_gifs !== false;
    $('#cfg-trajectory-path').value = log.trajectory_path || 'trajectories';

    const tel = config.telemetry || {};
    $('#cfg-telemetry').checked = tel.enabled !== false;

    const trace = config.tracing || {};
    $('#cfg-tracing').checked = !!trace.enabled;
    $('#cfg-tracing-provider').value = trace.provider || 'phoenix';
    $('#cfg-tracing-provider').dispatchEvent(new Event('change'));
    $('#cfg-langfuse-secret').value = trace.langfuse_secret_key || '';
    $('#cfg-langfuse-public').value = trace.langfuse_public_key || '';
    $('#cfg-langfuse-host').value = trace.langfuse_host || '';

    $('#config-loading').style.display = 'none';
    $('#config-form').style.display = '';
  } catch (err) {
    $('#config-loading').innerHTML =
      `<div class="empty-state"><p>Failed to load config: ${err.message}</p></div>`;
  }
}

function buildConfigData() {
  const provider = $('#cfg-provider').value;
  const model = provider ? $('#cfg-model').value : '';
  const authMode = provider ? $('#cfg-auth-mode').value : '';
  const apiKey = provider ? $('#cfg-api-key').value : '';
  const baseUrl = provider ? $('#cfg-base-url').value : '';

  return {
    llm_profiles: {
      manager: { provider_family: provider, model, auth_mode: authMode, api_key: apiKey, base_url: baseUrl },
      executor: { provider_family: provider, model, auth_mode: authMode, api_key: apiKey, base_url: baseUrl },
      fast_agent: { provider_family: provider, model, auth_mode: authMode, api_key: apiKey, base_url: baseUrl },
    },
    agent: {
      max_steps: parseInt($('#cfg-max-steps').value) || 15,
      reasoning: $('#cfg-reasoning').checked,
      streaming: $('#cfg-streaming').checked,
      executor: { vision: $('#cfg-vision-executor').checked },
      manager: { vision: $('#cfg-vision-manager').checked },
    },
    device: {
      serial: $('#cfg-serial').value || null,
      use_tcp: $('#cfg-use-tcp').checked,
      auto_setup: $('#cfg-auto-setup').checked,
    },
    logging: {
      debug: $('#cfg-debug').checked,
      trajectory_gifs: $('#cfg-trajectory-gifs').checked,
      trajectory_path: $('#cfg-trajectory-path').value || 'trajectories',
    },
    telemetry: {
      enabled: $('#cfg-telemetry').checked,
    },
    tracing: {
      enabled: $('#cfg-tracing').checked,
      provider: $('#cfg-tracing-provider').value,
      langfuse_secret_key: $('#cfg-langfuse-secret').value,
      langfuse_public_key: $('#cfg-langfuse-public').value,
      langfuse_host: $('#cfg-langfuse-host').value,
    },
  };
}

$('#cfg-save-all').addEventListener('click', async () => {
  const data = buildConfigData();
  setCfgStatus('cfg-global-status', 'Saving...');
  try {
    await api.post('/api/config', { data });
    setCfgStatus('cfg-global-status', 'Saved', true);
  } catch (err) {
    setCfgStatus('cfg-global-status', `Error: ${err.message}`, false);
  }
});

$('#cfg-refresh').addEventListener('click', loadConfig);

$('#cfg-save-provider').addEventListener('click', async () => {
  const provider = $('#cfg-provider').value;
  if (!provider) {
    setCfgStatus('cfg-provider-status', 'Select a provider', false);
    return;
  }
  const model = $('#cfg-model').value;
  const apiKey = $('#cfg-api-key').value;
  const baseUrl = $('#cfg-base-url').value;
  const authMode = $('#cfg-auth-mode').value;

  setCfgStatus('cfg-provider-status', 'Configuring...');
  try {
    await api.post('/api/config/provider', { provider, model, api_key: apiKey, base_url: baseUrl, auth_mode: authMode });
    setCfgStatus('cfg-provider-status', 'Provider configured', true);
  } catch (err) {
    // Fallback: write provider fields directly and try the mobilerun CLI.
    try {
      await api.post('/api/config/provider/cli', { provider, model, api_key: apiKey, base_url: baseUrl, auth_mode: authMode });
      setCfgStatus('cfg-provider-status', 'Provider configured (CLI)', true);
    } catch (err2) {
      setCfgStatus('cfg-provider-status', `Error: ${err2.message}`, false);
    }
  }
});

/* ── Config panel init ─────────────────────────────────────────── */
loadProviderMeta();
document.querySelector('.tab[data-pane="pane-config"]')?.addEventListener('click', () => {
  if (!$('#config-form').style.display || $('#config-form').style.display === 'none') {
    loadConfig();
  }
}, { once: false });
