#!/usr/bin/env python3
"""Fitness checks: what a healthy repository looks like (docs/adr/0002).

    python3 scripts/fitness.py              repo checks (fast, no network)

Every check exists because its failure happened once. Exit 1 if any fails.

The internal-names check reads its denylist from PUBLIC_DENYLIST (the pattern
text itself, which CI supplies as a secret) or from the workspace this
checkout sits in. The patterns never live in this public repository.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

FAILURES: list[str] = []


def fail(check: str, msg: str) -> None:
    FAILURES.append(f"{check}: {msg}")


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True,
                          text=True, check=True).stdout


def tracked() -> list[str]:
    return [p for p in git("ls-files", "-z").split("\0") if p]


# ── internal names (org ADR: public repositories name no infrastructure) ──

GENERIC = [
    r"op://",                                        # secret-store references
    r"\b10\.\d{1,3}\.\d{1,3}\.\d{1,3}\b",            # private IPv4
    r"\b192\.168\.\d{1,3}\.\d{1,3}\b",
    r"\b172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b",
    r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b",  # CGNAT / tailnets
    r"/Users/[a-z0-9_-]+/",                          # local home paths
    r"/home/[a-z0-9_-]+/",
]
SKIP_FILES = {"scripts/fitness.py"}


def denylist() -> list[str]:
    text = os.environ.get("PUBLIC_DENYLIST", "")
    if not text:
        f = ROOT.parent.parent / "private" / "denylist.txt"
        if ROOT.parent.name == "repos" and f.exists():
            text = f.read_text()
    pats = [ln.strip() for ln in text.splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")]
    if not pats:
        print("  note: no private denylist (PUBLIC_DENYLIST or the workspace); "
              "checking generic patterns only", file=sys.stderr)
    return pats


def check_internal_names() -> None:
    rx = re.compile("|".join(f"(?:{p})" for p in GENERIC + denylist()), re.I)

    def scan(where: str, text: str) -> None:
        for m in rx.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            # Report where, never the matched text: CI logs are public.
            fail("internal-names", f"{where}:{line} matches a denylisted pattern")
            return

    for path in tracked():
        if path in SKIP_FILES:
            continue
        p = ROOT / path
        try:
            scan(path, p.read_text())
        except (UnicodeDecodeError, IsADirectoryError, FileNotFoundError):
            continue
    for sha in git("rev-list", "HEAD").split():
        scan(f"commit {sha[:7]} message", git("log", "-1", "--format=%B", sha))
    extra = os.environ.get("FITNESS_EXTRA_TEXT", "")
    if extra:
        scan("pull request title/body", extra)


# ── media and scratch stay out of git (org ADR: media never enters git) ──

MEDIA_EXT = {".mp4", ".mov", ".mkv", ".m4v", ".avi", ".wav", ".m4a", ".mp3", ".mxf"}
SCRATCH_DIRS = {"raw", "work", "upload", "clips"}
# Event photos go in the media folder: phone photos carry GPS and faces. The
# only image a talk folder publishes is its YouTube thumbnail.
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".webp", ".gif", ".tif", ".tiff"}
MAX_BYTES = 5_000_000


def check_media() -> None:
    for path in tracked():
        p = Path(path)
        if p.suffix.lower() in MEDIA_EXT:
            fail("media", f"{path} is a media file")
        elif path.startswith("content/") and p.suffix.lower() in IMAGE_EXT and p.name != "thumbnail.jpg":
            fail("media", f"{path} is a photo; event photos go in the media folder")
        elif path.startswith("content/") and SCRATCH_DIRS & set(p.parts):
            fail("media", f"{path} is inside a media/scratch folder")
        elif (ROOT / p).is_file() and (ROOT / p).stat().st_size > MAX_BYTES:
            fail("media", f"{path} is over {MAX_BYTES // 1_000_000} MB")


# ── the Telegram group is for people who have been to a meetup ──

TELEGRAM = "t.me/" + "agntacc"


def check_telegram() -> None:
    """Nothing published from here (descriptions, write-ups, video cards)
    shows the group's link."""
    for path in tracked():
        p = ROOT / path
        if not p.is_file() or p.stat().st_size > MAX_BYTES:
            continue
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            continue
        if TELEGRAM in text:
            fail("telegram", f"{path} shows the Telegram group's link")


# ── generated text in sync (docs/adr/0001) ──

def check_youtube_md() -> None:
    import youtube_md
    for event in sorted(p for p in (ROOT / "content").iterdir() if p.is_dir()):
        for folder in sorted(p for p in event.iterdir() if p.is_dir() and p.name[:2].isdigit()):
            want = youtube_md.for_talk(folder)
            if want is None:
                continue
            md = folder / "youtube.md"
            if not md.exists() or md.read_text() != want:
                fail("youtube-md", f"{md.relative_to(ROOT)} is stale: run scripts/youtube_md.py")
            # A placeholder link in description.md (X_URL, GITHUB_URL) would be
            # published as text. VIDEO_URL is in the heading, which youtube.md drops.
            if "_URL" in want:
                fail("youtube-md", f"{md.relative_to(ROOT)} has a placeholder link: fill it in or drop it")


def check_transcripts() -> None:
    """Every transcript paragraph is already tidy: no um/uh, [laughter] or "the the" (ADR 0004)."""
    import talk_transcript
    for md in sorted((ROOT / "content").glob("*/*/transcript.md")):
        for n, line in enumerate(md.read_text().splitlines(), 1):
            m = re.match(r"\*\*\[[\d:]+\]\*\* (.*)$", line)
            if m and talk_transcript.tidy(m[1]) != m[1]:
                fail("transcripts", f"{md.relative_to(ROOT)}:{n} is not tidy: run scripts/talk_transcript.py --tidy {md.relative_to(ROOT)}")
                break


def check_grammar() -> None:
    """Every transcript has been through grammar.py, which notes it in the provenance line (ADR 0007)."""
    for md in sorted((ROOT / "content").glob("*/*/transcript.md")):
        if "grammar-corrected" not in md.read_text().lower():
            fail("grammar", f"{md.relative_to(ROOT)} is not grammar-corrected: run scripts/grammar.py {md.relative_to(ROOT)}")


def check_shorts() -> None:
    """Every Short shares one end card and one rulebook (ADR 0008): each Short's page splices the end card in,
    and the house rules the skills point to exist."""
    for page in ("short.html", "news_short.html"):
        text = (ROOT / "scripts" / page).read_text()
        for mark in ("/*ENDCARD:CSS*/", "<!--ENDCARD:HTML-->", "/*ENDCARD:JS*/"):
            if mark not in text:
                fail("shorts", f"scripts/{page} lacks {mark}: the end card comes from scripts/endcard.html, not a copy")
    if not (ROOT / ".claude/skills/short-critic/references/house-rules.md").is_file():
        fail("shorts", "the house rules (.claude/skills/short-critic/references/house-rules.md) are missing")
    # Each fixes a failure that once stopped a scheduled run: a transcriber refusal crashed the voice check, and a
    # page that never finished loading hung the receipt tool.
    if "REFUSAL.search(" not in (ROOT / "scripts/short_checks.py").read_text():
        fail("shorts", "scripts/short_checks.py no longer tells a transcriber's content refusal from a tool failure")
    if "signal.alarm(LIMIT)" not in (ROOT / "scripts/receipt.py").read_text():
        fail("shorts", "scripts/receipt.py has no time limit on the whole receipt")
    # Stand-ins from real news Shorts must stay refused; a name with its context must stay allowed.
    if "short_checks.stand_ins(" not in (ROOT / "scripts/tts.py").read_text():
        fail("shorts", "scripts/tts.py no longer refuses a news script that stands in for a name")
    from short_checks import stand_ins
    for line in ("The US regulator cleared SpaceX.", "Biggest IPO ever: Claude's maker.", "In March, rival Amazon said no.",
                 "America's FCC cleared SpaceX."):
        if not stand_ins(line):
            fail("shorts", f"scripts/short_checks.py no longer finds the stand-in in {line!r}")
    if stand_ins("Anthropic, the company that makes Claude, beat Nvidia, which makes AI chips. That's creator money."):
        fail("shorts", "scripts/short_checks.py refuses a name with its context")
    from short_checks import credits
    if "short_checks.credits(" not in (ROOT / "scripts/tts.py").read_text() or not credits("It has 90 days, Reuters reports."):
        fail("shorts", "scripts/tts.py no longer refuses a news script that credits an outlet")
    from short_checks import tags
    if "short_checks.tags(" not in (ROOT / "scripts/tts.py").read_text() or not tags("Most pick DeepSeek, the FBI says."):
        fail("shorts", "scripts/tts.py no longer refuses a sentence that ends on who said it")
    if tags("The FBI says most hackers use DeepSeek."):
        fail("shorts", "scripts/short_checks.py refuses a sentence that says who said it first")
    if "short_checks.crowded(" not in (ROOT / "scripts/news_short.py").read_text():
        fail("shorts", "scripts/news_short.py no longer checks the figures on screen")
    from short_checks import crowded, figures
    if not crowded([("counter", figures("17,000")), ("receipt", figures("where only 17,000 satellites exist"))]):
        fail("shorts", "scripts/short_checks.py no longer finds a figure shown twice besides the caption")
    if figures("The S&P 500 fell as H100 sales slowed on Oct 25 at 4:30 p.m."):
        fail("shorts", "scripts/short_checks.py reads names, dates or times as figures")


def main() -> None:
    checks = [("shorts", check_shorts), ("internal-names", check_internal_names), ("media", check_media),
              ("youtube-md", check_youtube_md), ("transcripts", check_transcripts),
              ("grammar", check_grammar), ("telegram", check_telegram)]
    for name, fn in checks:
        before = len(FAILURES)
        fn()
        print(f"  {'ok  ' if len(FAILURES) == before else 'FAIL'} {name}")
    for f in FAILURES:
        print(f"  ✗ {f}", file=sys.stderr)
    sys.exit(1 if FAILURES else 0)


if __name__ == "__main__":
    main()
