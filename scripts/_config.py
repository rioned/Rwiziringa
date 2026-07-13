"""
_config.py — robust config loader shared by all scripts.

Why this exists:
The Mobilerun CLI that writes ~/.config/droidrun/config.yaml can be a NEWER
build than the `mobilerun` package installed in this venv. Newer builds add
extra config keys (e.g. `device.portal_mode`). The installed package builds
several config sections with strict keyword args, so an unknown key raises:

    TypeError: DeviceConfig.__init__() got an unexpected keyword argument 'portal_mode'

`load_config()` below reads the same YAML file `ConfigLoader.load()` would, but
first drops any keys the *installed* dataclasses don't understand, so the config
loads no matter which build wrote it. Everything the installed package supports
is preserved untouched.
"""

from __future__ import annotations

import dataclasses
import os
from pathlib import Path

import yaml

from mobilerun.config_manager import ConfigLoader, MobileConfig
from mobilerun.config_manager import config_manager as _cm

# Sections that MobileConfig.from_dict() builds with strict **kwargs.
# Each must be filtered to fields the installed dataclass actually accepts.
_STRICT_SECTIONS = {
    "device": _cm.DeviceConfig,
    "telemetry": _cm.TelemetryConfig,
    "tracing": _cm.TracingConfig,
    "logging": _cm.LoggingConfig,
    "tools": _cm.ToolsConfig,
    "credentials": _cm.CredentialsConfig,
}


def _find_config_path() -> Path | None:
    """Mirror ConfigLoader's resolution order for the user config file."""
    env_config = os.environ.get("MOBILERUN_CONFIG") or os.environ.get("DROIDRUN_CONFIG")
    if env_config and Path(env_config).exists():
        return Path(env_config)
    user_path = ConfigLoader.get_user_config_path()
    return user_path if user_path.exists() else None


def load_config() -> MobileConfig:
    """Load the user's config.yaml, tolerating keys the installed build lacks."""
    path = _find_config_path()
    if path is None:
        # No user config yet — fall back to package defaults / first-run init.
        return ConfigLoader.load()

    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}

    dropped: list[str] = []
    for section_name, dataclass_type in _STRICT_SECTIONS.items():
        section = data.get(section_name)
        if isinstance(section, dict):
            valid = {fld.name for fld in dataclasses.fields(dataclass_type)}
            for key in list(section):
                if key not in valid:
                    dropped.append(f"{section_name}.{key}")
                    section.pop(key)

    if dropped:
        print(f"ℹ  Ignoring config keys unknown to installed mobilerun: {', '.join(dropped)}")

    return MobileConfig.from_dict(data)
