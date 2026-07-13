#!/usr/bin/env python3
"""
04_facebook_invite.py — Invite friends-of-friends on Facebook via the Android app.

Opens the Facebook app, navigates to your Friends list, and for each of the
first 10 friends visible, opens their profile and sends friend requests to 3
of their friends (max 30 total invites, capped at 100 agent steps).

Usage:
    python 04_facebook_invite.py
    python 04_facebook_invite.py --reasoning      # Manager+Executor planning
    python 04_facebook_invite.py --device RF8N30XXXXX
    python 04_facebook_invite.py --dry-run         # just print the plan, don't execute

Requirements:
    - Facebook app installed on the phone
    - Logged into Facebook within the app
    - mobilerun SDK installed + configured (see README.md)
"""

import argparse
import asyncio
import json
import sys

from mobilerun import MobileAgent

from _config import load_config


GOAL = (
    "You are automating the Facebook Android app. Follow these steps exactly:\n"
    "\n"
    "1. OPEN the Facebook app. If you see a login screen, stop and report 'NOT_LOGGED_IN'.\n"
    "\n"
    "2. NAVIGATE to the Friends list:\n"
    "   - Tap the hamburger menu (☰ three lines, usually top-right or top-left).\n"
    "   - Scroll and tap 'Friends' or 'See all friends'.\n"
    "\n"
    "3. SCROLL through the friends list until you see at least 10 friends.\n"
    "\n"
    "4. For EACH of the first 10 friends, do the following:\n"
    "   a. Tap on the friend's name to open their profile.\n"
    "   b. On their profile, find the 'Friends' section and tap it to expand.\n"
    "      (It may say 'X mutual friends' or 'X friends').\n"
    "   c. Scroll through their friend list and tap 'Add Friend' on up to 3 visible friends.\n"
    "      - If 'Add Friend' is not visible (they're already friends or requested), skip.\n"
    "      - Try to send exactly 3 requests per friend, but accept fewer if unavailable.\n"
    "   d. Go back to YOUR friend list before moving to the next friend.\n"
    "\n"
    "5. After processing all 10 friends (or if you hit 100 total actions / steps),\n"
    "   stop and report:\n"
    "   - Total friend requests sent\n"
    "   - How many friends you processed\n"
    "   - Any friends you had to skip and why\n"
    "\n"
    "RULES:\n"
    "  - DO NOT post, comment, like, or message anyone. Only send friend requests.\n"
    "  - If you see 'Already Sent' or 'Pending', skip that person.\n"
    "  - If Facebook shows a rate-limit warning ('You are sending too many requests'),\n"
    "    pause and wait, then continue.\n"
    "  - If you get stuck or lost, try pressing the back button to return to your\n"
    "    friend list and restart from there.\n"
    "  - Report back exactly which friend requests were sent and to whom.\n"
    "  - It's better to send fewer requests correctly than to send more incorrectly.\n"
    "\n"
    "Complete when: you've either sent ~30 requests, processed 10 friends, or hit\n"
    "the step limit. Report a summary of what was accomplished."
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Invite friends-of-friends on Facebook via Android app."
    )
    parser.add_argument(
        "--device",
        default=None,
        help="ADB serial (default: auto-detect the device).",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=100,
        help="Max agent steps (default 100 — Facebook automation is complex).",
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
        print("FACEBOOK INVITE AUTOMATION — DRY RUN")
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

    # Vision helps a lot with reading profile names, friend lists, and buttons.
    config.agent.fast_agent.vision = True
    config.agent.manager.vision = True
    config.agent.executor.vision = True

    print("=" * 60)
    print("FACEBOOK INVITE AUTOMATION")
    print("=" * 60)
    print(f"  Goal         : Open Facebook → Friends → invite friends-of-friends")
    print(f"  Max steps    : {args.steps}")
    print(f"  Reasoning    : {'ON' if args.reasoning else 'OFF'}")
    print(f"  Device       : {args.device or 'auto-detect'}")
    print(f"\n▶ Starting automation...\n")

    agent = MobileAgent(goal=GOAL, config=config)
    result = await agent.run()

    print("\n" + "─" * 60)
    print(f"{'✅ SUCCESS' if result.success else '❌ FAILED'}")
    print(f"  Steps used : {result.steps}/{args.steps}")
    print(f"  Reason     : {result.reason}")

    if hasattr(result, 'structured_output') and result.structured_output:
        print(f"  Output     : {result.structured_output}")

    print("─" * 60)


if __name__ == "__main__":
    asyncio.run(main())
