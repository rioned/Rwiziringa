#!/usr/bin/env python3
"""
03_batch_routine.py — Run a LIST of tasks in sequence (a "routine").

Real automation is usually more than one command. This script runs several
tasks back-to-back on the same device and prints a summary table at the end.
Use it for a morning routine, a QA smoke-test checklist, keeping an app streak
alive, etc. Pair it with cron / Task Scheduler to make it recurring.

Each task gets a fresh agent (fresh planning) but reuses the same loaded config
and device, so you only configure once.

Usage:
    python 03_batch_routine.py
    python 03_batch_routine.py --device RF8N30XXXXX --reasoning

Edit the TASKS list below to define your own routine.
"""

import argparse
import asyncio

from mobilerun import MobileAgent

from _config import load_config

# ── Define your routine here ────────────────────────────────────────────────
# Each string is one natural-language task, run top to bottom.
TASKS = [
    "Open the Settings app and make sure Wi-Fi is turned ON, then complete.",
    "Go to the home screen, then open the Clock app, then complete.",
    "Take a screenshot of the current screen, then complete.",
]
# ────────────────────────────────────────────────────────────────────────────


async def run_one(goal: str, config) -> tuple[bool, str, int]:
    """Run a single task with its own agent. Returns (success, reason, steps)."""
    agent = MobileAgent(goal=goal, config=config)
    result = await agent.run()
    return result.success, result.reason, result.steps


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run a batch routine of tasks on the phone.")
    parser.add_argument("--device", default=None, help="ADB serial (default: auto-detect).")
    parser.add_argument("--steps", type=int, default=15, help="Max steps per task (default 15).")
    parser.add_argument("--reasoning", action="store_true", help="Use Manager+Executor planning per task.")
    parser.add_argument("--stop-on-fail", action="store_true", help="Abort the routine if a task fails.")
    args = parser.parse_args()

    config = load_config()
    if args.device:
        config.device.serial = args.device
    config.agent.max_steps = args.steps
    config.agent.reasoning = args.reasoning

    results = []
    for i, task in enumerate(TASKS, start=1):
        print(f"\n{'=' * 60}\n▶ Task {i}/{len(TASKS)}: {task}\n{'=' * 60}")
        success, reason, steps = await run_one(task, config)
        results.append((i, task, success, reason, steps))
        status = "✅ OK" if success else "❌ FAIL"
        print(f"{status} — {reason} ({steps} steps)")
        if not success and args.stop_on_fail:
            print("\n⛔ Stopping routine because --stop-on-fail is set.")
            break

    # Summary
    print(f"\n\n{'#' * 60}\n SUMMARY\n{'#' * 60}")
    ok = sum(1 for r in results if r[2])
    for i, task, success, reason, steps in results:
        mark = "✅" if success else "❌"
        print(f"{mark} Task {i}: {task[:50]}{'…' if len(task) > 50 else ''}")
    print(f"\n{ok}/{len(results)} tasks succeeded.")


if __name__ == "__main__":
    asyncio.run(main())
