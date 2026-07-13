# Mobilerun automation scripts

Three ready-to-run Python scripts that drive your Android phone with the
Mobilerun SDK, through the **Mobilerun Portal** app you already installed.

| Script | What it does |
|--------|--------------|
| `01_run_task.py` | Run **any** natural-language task (`"open settings and turn on dark mode"`). The general-purpose starting point. |
| `02_extract_device_info.py` | **Extract structured data** off the screen into a typed Python object (Android version, model, battery %). The pattern for scraping data from apps. |
| `03_batch_routine.py` | Run a **list of tasks in sequence** (a routine/checklist) and print a summary. Combine with cron to make it recurring. |
| `_config.py` | Shared helper (not run directly). Loads your `config.yaml` and safely ignores any keys the installed `mobilerun` build doesn't understand. |

> **Run the scripts from inside this folder** (`cd /home/lab/droidrun/scripts`) so
> they can import `_config.py`.

---

## Step-by-step: run these on your local PC

### 1. Install ADB and confirm the phone is connected

```bash
adb devices
```

You should see your device listed as `device` (not `unauthorized`). If it's
empty: enable **Developer options → USB debugging** on the phone, replug USB,
and accept the "Allow USB debugging?" prompt.

Copy the serial shown (e.g. `RF8N30XXXXX`) — you'll pass it with `--device` if
you have more than one device connected.

### 2. Make sure the Portal app is active on the phone

You said it's installed. Confirm the accessibility service is ON:
**Android Settings → Accessibility → Mobilerun Portal → enable**, and grant the
overlay permission if asked. Then verify the PC can reach it:

```bash
adb shell content query --uri content://com.mobilerun.portal/ping
```

A `status: success` response means the Portal is reachable.

### 3. Create a Python environment and install Mobilerun

These scripts `import mobilerun`, so it must be installed **as a library** in
the same environment you run them from. Using [uv](https://docs.astral.sh/uv/)
(Python must be `>=3.11,<3.14`):

```bash
cd /home/lab/droidrun/scripts

uv venv --python 3.12          # create .venv
source .venv/bin/activate       # activate it (Linux/macOS)

# Install the SDK. Include the [anthropic] extra only if you use Claude.
uv pip install "mobilerun[anthropic]"
# (OpenAI, Gemini, DeepSeek, Ollama, OpenRouter are included without extras.)
```

> **If the install times out** (e.g. `Failed to download pyarrow ... operation
> timed out`), it's just a slow mirror — **run the same `uv pip install`
> command again**. uv reuses what already downloaded and resumes. A couple of
> retries clears it.

> Plain `pip` works too: `python -m venv .venv && source .venv/bin/activate && pip install "mobilerun[anthropic]"`

### 4. Configure your LLM provider (one time)

This writes `~/.config/droidrun/config.yaml`, which all three scripts load
automatically via `ConfigLoader.load()`.

```bash
mobilerun configure
```

Pick a provider, auth method, and model. Alternatively export a key
(`export ANTHROPIC_API_KEY=...` / `OPENAI_API_KEY` / `GOOGLE_API_KEY`) — the
config picks it up. Quick sanity check that everything is wired up:

```bash
mobilerun run "What app is currently open?"
```

### 5. Run the scripts

```bash
# Script 1 — one-off task
python 01_run_task.py "Open Settings and tell me the Android version"
python 01_run_task.py "Open Chrome and search for the weather" --vision

# Script 2 — extract structured data
python 02_extract_device_info.py

# Script 3 — run the whole routine defined in the file
python 03_batch_routine.py
python 03_batch_routine.py --reasoning --stop-on-fail
```

If you have **multiple** devices plugged in, add `--device <serial>` to any script.

### 6. (Optional) Make a routine recurring

Once `03_batch_routine.py` works, schedule it. Example — run every day at 9am
via cron (Linux/macOS), using the venv's Python so imports resolve:

```bash
crontab -e
# add this line:
0 9 * * * cd /home/lab/droidrun/scripts && ./.venv/bin/python 03_batch_routine.py >> routine.log 2>&1
```

---

## Customizing

- **New task:** just change the string you pass to `01_run_task.py`.
- **Different data to extract:** edit the `DeviceInfo` Pydantic model and the
  `goal` in `02_extract_device_info.py`.
- **Your own routine:** edit the `TASKS` list at the top of `03_batch_routine.py`.

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `ModuleNotFoundError: mobilerun` | The venv isn't active or the SDK isn't installed there. Re-run step 3 with the venv activated. |
| Agent can't see/tap elements | Portal accessibility service is off — re-check step 2. |
| `no devices/emulators found` | `adb devices` is empty — re-check step 1. |
| Model / auth errors | Re-run `mobilerun configure` or export the provider API key (step 4). |
| Multiple devices error | Pass `--device <serial>` from `adb devices`. |
| `TypeError: DeviceConfig.__init__() got an unexpected keyword argument 'portal_mode'` | Your `config.yaml` was written by a newer `mobilerun` build than the one installed here. The scripts already handle this via `_config.py` (it drops unknown keys) — just make sure you run them from this folder. |
| Install download timed out | Slow PyPI mirror — re-run `uv pip install "mobilerun[anthropic]"`; it resumes. |

Reference: <https://docs.mobilerun.ai/framework/quickstart> and the local SDK docs
in `../mobilerun/docs/sdk/droid-agent.mdx`.
