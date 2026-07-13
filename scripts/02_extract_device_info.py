#!/usr/bin/env python3
"""
02_extract_device_info.py — Extract STRUCTURED data from your phone's screen.

Instead of just doing an action, this script asks the agent to read information
off the phone and return it as a typed Python object (a Pydantic model). This is
the pattern you use for scraping data out of native apps: prices, order status,
battery %, sensor readings, a contact's details, etc.

Here it opens Settings and pulls out basic device info as structured JSON.

Usage:
    python 02_extract_device_info.py
    python 02_extract_device_info.py --device RF8N30XXXXX

Change the `goal` string and the `DeviceInfo` model below to extract whatever
data you need from any app.
"""

import argparse
import asyncio

from pydantic import BaseModel, Field

from mobilerun import MobileAgent

from _config import load_config


# 1) Describe the shape of the data you want back.
class DeviceInfo(BaseModel):
    """Basic Android device information read from the Settings app."""
    android_version: str = Field(description="Android OS version, e.g. '14'")
    model: str = Field(description="Phone model name, e.g. 'Pixel 8'")
    battery_percent: int = Field(description="Current battery charge as a whole number 0-100")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Extract structured device info from the phone.")
    parser.add_argument("--device", default=None, help="ADB serial (default: auto-detect).")
    args = parser.parse_args()

    config = load_config()
    if args.device:
        config.device.serial = args.device
    config.agent.max_steps = 20
    # Vision helps the model read values reliably off Settings screens.
    config.agent.fast_agent.vision = True

    goal = (
        "Open the Settings app. Find the Android version, the phone model, and the "
        "current battery percentage. Report those three values, then complete."
    )

    # 2) Pass the model via `output_model` — the agent parses the final answer into it.
    agent = MobileAgent(goal=goal, config=config, output_model=DeviceInfo)
    result = await agent.run()

    print("\n" + "─" * 50)
    print(f"✅ Success: {result.success}  ({result.steps} steps)")

    if result.success and result.structured_output:
        info: DeviceInfo = result.structured_output
        print("\n📦 Extracted structured data:")
        print(f"   Android version : {info.android_version}")
        print(f"   Model           : {info.model}")
        print(f"   Battery         : {info.battery_percent}%")
        # It's a real Pydantic object, so you can serialize it however you like:
        print("\n   JSON:", info.model_dump_json())
    else:
        print(f"⚠  No structured output. Reason: {result.reason}")


if __name__ == "__main__":
    asyncio.run(main())
