#!/usr/bin/env python3
"""
01_run_task.py — Run ANY natural-language task on your Android phone.

This is the "hello world" of the Mobilerun Python SDK. You give it a goal in
plain English and the agent taps / types / swipes on your phone to achieve it,
using the Mobilerun Portal app you already installed.

Usage:
    python 01_run_task.py "Open Settings and tell me the Android version"
    python 01_run_task.py "Open Chrome and search for weather in Berlin" --vision
    python 01_run_task.py "Turn on dark mode" --reasoning --device RF8N30XXXXX

Requirements (see scripts/README.md):
    - `mobilerun` installed in this Python env  (uv pip install "mobilerun[anthropic]")
    - `mobilerun configure` already run once (picks your LLM provider + key)
    - Phone connected via `adb devices`, Portal app + accessibility service enabled
"""

import argparse
import asyncio

from mobilerun import MobileAgent

from _config import load_config


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run a natural-language task on your phone.")
    parser.add_argument("goal", help="What you want the phone to do, in plain English.")
    parser.add_argument("--device", default=None, help="ADB serial (default: auto-detect the one connected device).")
    parser.add_argument("--steps", type=int, default=15, help="Max agent steps before giving up (default 15).")
    parser.add_argument("--vision", action="store_true", help="Send screenshots to the model (better on visual apps).")
    parser.add_argument("--reasoning", action="store_true", help="Use Manager+Executor planning for complex tasks.")
    args = parser.parse_args()

    # Load the SAME config you set up with `mobilerun configure`
    # (~/.config/droidrun/config.yaml). This gives the agent your LLM provider + key.
    config = load_config()

    # Apply our command-line overrides onto that config.
    if args.device:
        config.device.serial = args.device
    config.agent.max_steps = args.steps
    config.agent.reasoning = args.reasoning
    if args.vision:
        config.agent.fast_agent.vision = True
        config.agent.manager.vision = True
        config.agent.executor.vision = True

    print(f"▶ Goal: {args.goal}\n")

    agent = MobileAgent(goal=args.goal, config=config)
    result = await agent.run()

    print("\n" + "─" * 50)
    print(f"✅ Success : {result.success}")
    print(f"📝 Reason  : {result.reason}")
    print(f"🔢 Steps   : {result.steps}")


if __name__ == "__main__":
    asyncio.run(main())
