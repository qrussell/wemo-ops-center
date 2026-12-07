#!/usr/bin/env python3
"""Post a release announcement to the Cielo Cloud Discord (#wemo-announcements).

Usage: python3 .github/scripts/discord_announce.py vX.Y.Z [--dry-run]

Run by .github/workflows/discord-announce.yml when a GitHub release is published. The
webhook URL comes from the repository secret DISCORD_RELEASE_WEBHOOK (Settings > Secrets and
variables > Actions); it is never kept in the repository. Without it the job says so and passes.

The message is built from release-notes/vX.Y.Z.md: the release title, the first paragraph of
"What's New", the ### headings under it, and links to the release and the website.
--dry-run prints the JSON instead of posting. A failed post is a warning, never a failed job:
the release itself has already happened.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

REPO = "https://github.com/qrussell/wemo-ops-center"
SITE = "https://wemo.cielocloud.org"
COLOR = 0x10B981  # emerald, the website's accent
MAX_DESCRIPTION = 4000  # Discord's embed description limit is 4096
SKIP_HEADINGS = ("tested",)


def plain(text):
    """Drop leading emoji/symbols and markdown links from a heading."""
    text = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", text)
    return re.sub(r"^[^\w*`]+", "", text).strip()


def parse_notes(text):
    """Return (title, summary, highlights) from a release-notes file."""
    title, summary, highlights = "", [], []
    in_new = False
    summary_done = False
    for line in text.splitlines():
        m = re.match(r"^\*\*Release Title:\*\*\s*(.+?)\s*$", line)
        if m:
            title = m.group(1)
            continue
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            in_new = "what's new" in m.group(1).lower()
            summary_done = summary_done or bool(summary)
            continue
        if not in_new:
            continue
        m = re.match(r"^###\s+(.+?)\s*$", line)
        if m:
            summary_done = True
            heading = plain(m.group(1))
            if heading and heading.lower() not in SKIP_HEADINGS:
                highlights.append(heading)
            continue
        if not summary_done:
            if line.strip() and not line.lstrip().startswith(("*", "-", "|", ">")):
                summary.append(line.strip())
            elif summary:
                summary_done = True
    return title, " ".join(summary), highlights


def build_message(tag, notes_text):
    version = tag[1:] if tag.startswith("v") else tag
    title, summary, highlights = parse_notes(notes_text or "")
    # "v5.6.0 - Schedules Stored on the Plug" -> "Schedules Stored on the Plug"
    subtitle = re.sub(r"^v?\d+\.\d+\.\d+\s*[-–—:]\s*", "", title) if title else ""
    parts = []
    if summary:
        parts.append(summary)
    if highlights:
        parts.append("**Highlights**\n" + "\n".join(f"• {h}" for h in highlights))
    parts.append(
        f"[Release notes and downloads]({REPO}/releases/tag/{tag}) · [Website]({SITE})\n"
        "Update from the app's **Update** button, with `apt`/`dnf` on Linux, or "
        f"`docker pull ghcr.io/qrussell/wemo-ops-server:{version}`."
    )
    description = "\n\n".join(parts)
    if len(description) > MAX_DESCRIPTION:
        description = description[: MAX_DESCRIPTION - 1].rstrip() + "…"
    embed_title = f"Wemo Ops Center {version}" + (f": {subtitle}" if subtitle else "")
    return {
        "username": "Wemo Ops Center",
        "content": f"📦 **Wemo Ops Center {version}** is out!",
        "embeds": [{
            "title": embed_title[:256],
            "url": f"{REPO}/releases/tag/{tag}",
            "description": description,
            "color": COLOR,
        }],
        # Never ping @everyone or roles from text in the release notes.
        "allowed_mentions": {"parse": []},
    }


def main(argv):
    args = [a for a in argv[1:] if a != "--dry-run"]
    dry_run = "--dry-run" in argv
    if len(args) != 1 or not re.match(r"^v\d+\.\d+\.\d+$", args[0]):
        print("usage: discord_announce.py vX.Y.Z [--dry-run]", file=sys.stderr)
        return 2
    tag = args[0]
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        with open(os.path.join(root, "release-notes", f"{tag}.md"), encoding="utf-8") as f:
            notes = f.read()
    except OSError:
        print(f"WARNING - no release-notes/{tag}.md; posting a short announcement.")
        notes = ""
    message = build_message(tag, notes)
    if dry_run:
        print(json.dumps(message, indent=2, ensure_ascii=False))
        return 0
    webhook = os.environ.get("DISCORD_RELEASE_WEBHOOK", "").strip()
    if not webhook:
        print("No DISCORD_RELEASE_WEBHOOK secret: not posting to Discord.")
        return 0
    if not webhook.startswith(("https://discord.com/api/webhooks/",
                               "https://discordapp.com/api/webhooks/")):
        print("WARNING - DISCORD_RELEASE_WEBHOOK is not a Discord webhook URL; not posting.")
        return 0
    req = urllib.request.Request(
        webhook + ("&" if "?" in webhook else "?") + "wait=true",
        data=json.dumps(message).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": f"WemoOpsCenter-release ({REPO}, 1)"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            print(f"Posted the {tag} announcement to Discord (HTTP {resp.status}).")
    except urllib.error.HTTPError as e:
        # Never print the webhook URL; the error body has no secrets.
        print(f"WARNING - Discord refused the announcement: HTTP {e.code} {e.read()[:300]!r}")
    except (urllib.error.URLError, OSError) as e:
        print(f"WARNING - could not reach Discord: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
