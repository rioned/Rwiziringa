#!/usr/bin/env python3
"""
05_x_followers_scrape.py — Collect X/Twitter followers into a CSV file.

Opens the X (Twitter) Android app, navigates to a target user's profile,
goes to their Followers, scrolls through collecting names, @handles, bios,
and locations. Outputs a structured CSV.

Usage:
    python 05_x_followers_scrape.py
    python 05_x_followers_scrape.py --target @JollyMutesi --limit 1000
    python 05_x_followers_scrape.py --device RF8N30XXXXX
    python 05_x_followers_scrape.py --reasoning
    python 05_x_followers_scrape.py --dry-run

Requirements:
    - X (Twitter) app installed on the phone
    - Logged into X within the app
    - mobilerun SDK installed + configured (see README.md)
"""

import argparse
import asyncio
import csv
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from mobilerun import MobileAgent

from _config import load_config

OUTPUT_DIR = Path.home() / "droidrun" / "exports"

GOAL = (
    "You are automating the X (Twitter) Android app to collect follower data. "
    "DO NOT tap on individual profiles — just scroll the followers list and read what's visible.\n"
    "\n"
    "Follow these steps EXACTLY:\n"
    "\n"
    "1. OPEN the X (Twitter) app.\n"
    "\n"
    "2. Tap the search icon (magnifying glass, in the bottom navigation bar).\n"
    "\n"
    "3. Type '@JollyMutesi' in the search bar and press Enter/search.\n"
    "\n"
    "4. From search results, tap on the profile result for @JollyMutesi.\n"
    "\n"
    "5. On their profile page, tap 'Followers' or the followers count number.\n"
    "\n"
    "6. You are now on the Followers list. The list shows rows with:\n"
    "   - Profile picture | Display Name, @handle, Bio text\n"
    "   For EACH visible follower row, READ and RECORD:\n"
    "   - Display name\n"
    "   - @handle\n"
    "   - Bio (the text visible in the list)\n"
    "   - Location — look for location clues in bio (e.g. 'Kigali', 'Rwanda', '📍')\n"
    "   - What they do — infer from bio (e.g. 'Software Engineer', 'Journalist', 'Activist')\n"
    "\n"
    "7. After reading the visible followers, SCROLL DOWN to reveal more.\n"
    "   Scroll SMALL amounts to avoid navigating away from the list.\n"
    "\n"
    "8. REPEAT step 6-7 until you have collected at least 1000 profiles.\n"
    "\n"
    "CRITICAL — DATA OUTPUT FORMAT:\n"
    "Every 20 profiles, output ALL data collected so far as a JSON array "
    "enclosed between these EXACT markers:\n"
    "<<<JSON_START>>>\n"
    '[{"name":"...","handle":"@...","bio":"...","location":"...","what_they_do":"..."}]\n'
    "<<<JSON_END>>>\n"
    "\n"
    "Each profile object MUST use this exact schema:\n"
    '  name       : "Display Name"\n'
    '  handle     : "@username"\n'
    '  bio        : "Bio text visible in the list"\n'
    '  location   : "City, Country or region — extract from bio if shown, else empty"\n'
    '  what_they_do : "Infer from bio — e.g. Software engineer, Journalist"\n'
    "\n"
    "RULES:\n"
    "  - DO NOT post, like, retweet, follow, DM, or interact with anyone.\n"
    "  - DO NOT tap on individual profiles — only scroll and read.\n"
    "  - Stay on the Followers list page. If you leave, navigate back.\n"
    "  - Skip duplicates by @handle.\n"
    "  - If you see a rate-limit warning ('Rate limit exceeded'), pause and wait.\n"
    "  - If you get lost, press BACK repeatedly to return to the Followers list.\n"
    "  - Scroll slowly and in small amounts.\n"
    "  - It's better to collect fewer profiles correctly than more incorrectly.\n"
    "\n"
    "Complete when: you have at least 1000 unique profiles, or you hit the step limit. "
    "At the END, output the FINAL <<<JSON_START>>> block with ALL data collected. "
    "Then report: total unique profiles, duplicates skipped, any errors encountered."
)


def extract_json(text: str) -> list[dict]:
    """Extract JSON arrays from <<<JSON_START>>><<<JSON_END>>> markers."""
    objects = []
    pattern = r"<<<JSON_START>>>\s*(\[[\s\S]*?\])\s*<<<JSON_END>>>"
    matches = re.findall(pattern, text, re.DOTALL)
    for match in matches:
        try:
            data = json.loads(match)
            if isinstance(data, list):
                objects.extend(data)
        except json.JSONDecodeError:
            continue
    return objects


def deduplicate(profiles: list[dict]) -> list[dict]:
    """Remove duplicates by @handle, keeping the last occurrence."""
    seen: dict[str, dict] = {}
    for p in profiles:
        handle = p.get("handle", "").lower().strip()
        if handle:
            seen[handle] = p
    return list(seen.values())


def save_csv(profiles: list[dict], path: Path) -> None:
    """Write profiles to CSV file."""
    fieldnames = ["name", "handle", "bio", "location", "what_they_do"]
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for p in profiles:
            row = {k: p.get(k, "") for k in fieldnames}
            writer.writerow(row)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Collect X/Twitter followers into a CSV file via the Android app."
    )
    parser.add_argument(
        "--device",
        default=None,
        help="ADB serial (default: auto-detect the device).",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=10000,
        help="Max agent steps (default 10000 — large scraping task).",
    )
    parser.add_argument(
        "--reasoning",
        action="store_true",
        help="Use Manager+Executor planning for complex multi-step tasks.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the automation goal and exit without running.",
    )
    args = parser.parse_args()

    if args.dry_run:
        print("=" * 60)
        print("X FOLLOWER SCRAPER — DRY RUN")
        print("=" * 60)
        print(f"Max steps      : {args.steps}")
        print(f"Reasoning mode : {'ON' if args.reasoning else 'OFF'}")
        print(f"Device         : {args.device or 'auto-detect'}")
        print(f"\nGoal passed to MobileAgent:\n")
        print(GOAL)
        return

    config = load_config()
    if args.device:
        config.device.serial = args.device

    config.agent.max_steps = args.steps
    config.agent.reasoning = args.reasoning

    # Vision disabled — model doesn't support image input.

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    csv_path = OUTPUT_DIR / f"x_followers_jollymutesi_{timestamp}.csv"

    print("=" * 60)
    print("X FOLLOWER SCRAPER")
    print("=" * 60)
    print(f"  Goal         : Open X → @JollyMutesi → Followers → collect 1000 profiles")
    print(f"  Max steps    : {args.steps}")
    print(f"  Reasoning    : {'ON' if args.reasoning else 'OFF'}")
    print(f"  Device       : {args.device or 'auto-detect'}")
    print(f"  Output CSV   : {csv_path}")
    print(f"\n▶ Starting automation...\n")

    agent = MobileAgent(goal=GOAL, config=config)
    result = await agent.run()

    print("\n" + "─" * 60)
    print(f"{'✅ SUCCESS' if result.success else '❌ FAILED'}")
    print(f"  Steps used : {result.steps}/{args.steps}")
    print(f"  Reason     : {result.reason[:500] if result.reason else 'N/A'}...")

    if hasattr(result, "structured_output") and result.structured_output:
        print(f"  Output     : {result.structured_output}")

    print("─" * 60)

    # --- Parse JSON from the agent's output ---
    all_text = (result.reason or "") + " "
    if hasattr(result, "structured_output") and result.structured_output:
        all_text += str(result.structured_output) + " "

    profiles = extract_json(all_text)
    profiles = deduplicate(profiles)

    if profiles:
        save_csv(profiles, csv_path)
        print(f"\n✅ {len(profiles)} UNIQUE PROFILES SAVED")
        print(f"   CSV: {csv_path}")
        print(f"\n   First 5:")
        print(f"   {'Name':<28} {'Handle':<20} {'Location':<20}")
        print(f"   {'─'*28} {'─'*20} {'─'*20}")
        for p in profiles[:5]:
            name = (p.get("name", "") or "")[:27]
            handle = (p.get("handle", "") or "")[:19]
            loc = (p.get("location", "") or "")[:19]
            print(f"   {name:<28} {handle:<20} {loc:<20}")

        if len(profiles) < 1000:
            print(f"\n   ⚠ Only reached {len(profiles)}/1000 — increase --steps and re-run.")
    else:
        print(f"\n   ⚠ No structured data extracted from agent output.")
        if result.reason:
            print(f"   Raw reason (first 1000 chars):")
            print(f"   {(result.reason)[:1000]}")

    print("─" * 60)


if __name__ == "__main__":
    asyncio.run(main())
