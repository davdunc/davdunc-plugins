#!/usr/bin/env python3
"""List YouTube channels' uploads with the YouTube Data API v3 and append new
video URLs to meetings/sources.txt.

Optional. Lago Vista's own meeting videos are on Swagit, which the meetings agent
reads directly; use this only for other channels that post local meetings.

channels.list (contentDetails) -> uploads playlist -> playlistItems.list, paged.
Videos whose ID already appears in sources.txt or index.md are skipped.

Settings come from the environment (load them from an env file outside the repo,
for example ~/.config/lago-vista-civic/lago-vista.env, or from a Podman secret):

  YOUTUBE_API_KEY            the API key, or
  YOUTUBE_API_KEY_FILE       a file holding only the key (e.g. /run/secrets/youtube_api_key)
  YOUTUBE_CHANNEL_IDS        comma- or space-separated channel IDs (start with "UC")
                             and/or @handles (resolved via forHandle)
  LAGO_VISTA_MEETINGS_DIR    archive directory (default ./meetings)

The key is sent only to googleapis.com, in a request header rather than the URL,
and is never printed or written anywhere.
Standard library only.

Usage:
  list-youtube-uploads.py [--env-file PATH] [--since YYYY-MM-DD] [--dry-run]
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://www.googleapis.com/youtube/v3"
VIDEO_ID_RE = re.compile(r"(?:v=|youtu\.be/|/shorts/|/live/)([A-Za-z0-9_-]{11})")


def load_env_file(path: Path) -> None:
    """Load KEY=VALUE lines into os.environ without overriding values already set."""
    if not path.is_file():
        sys.exit(f"env file not found: {path}")
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        print(f"warning: {path} is readable by others (mode {mode:o}); run chmod 600 on it",
              file=sys.stderr)
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if key and value and key not in os.environ:
            os.environ[key] = value


def api_key() -> str:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    key_file = os.environ.get("YOUTUBE_API_KEY_FILE", "").strip()
    if not key and key_file:
        try:
            key = Path(key_file).read_text().strip()
        except OSError as exc:
            sys.exit(f"cannot read YOUTUBE_API_KEY_FILE: {exc.strerror}")
    if not key:
        sys.exit("no API key: set YOUTUBE_API_KEY or YOUTUBE_API_KEY_FILE (see lago-vista.env.example)")
    return key


def get(endpoint: str, params: dict, key: str) -> dict:
    # The key goes in a header, not the URL, so it stays out of URL logs.
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(
        f"{API}/{endpoint}?{query}",
        headers={"Accept": "application/json", "X-goog-api-key": key},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as exc:
        # The error body describes the problem; it does not echo the key.
        try:
            msg = json.load(exc).get("error", {}).get("message", "")
        except Exception:
            msg = ""
        sys.exit(f"YouTube API {endpoint} failed: HTTP {exc.code} {msg}".strip())
    except urllib.error.URLError as exc:
        sys.exit(f"YouTube API {endpoint} unreachable: {exc.reason}")


def channels() -> list:
    raw = os.environ.get("YOUTUBE_CHANNEL_IDS", "")
    found = [c for c in re.split(r"[,\s]+", raw) if c]
    if not found:
        sys.exit("set YOUTUBE_CHANNEL_IDS (see lago-vista.env.example)")
    return found


def uploads_playlist(channel: str, key: str) -> str:
    if channel.startswith("@"):
        params = {"part": "contentDetails", "forHandle": channel}
    else:
        params = {"part": "contentDetails", "id": channel}
    items = get("channels", params, key).get("items", [])
    if not items:
        sys.exit(f"channel not found: {channel}")
    return items[0]["contentDetails"]["relatedPlaylists"]["uploads"]


def list_uploads(playlist_id: str, key: str):
    """Yield (video_id, published_date, title), newest first."""
    token = None
    while True:
        params = {"part": "contentDetails,snippet", "playlistId": playlist_id, "maxResults": 50}
        if token:
            params["pageToken"] = token
        page = get("playlistItems", params, key)
        for item in page.get("items", []):
            vid = item["contentDetails"]["videoId"]
            published = item["contentDetails"].get("videoPublishedAt") or item["snippet"].get("publishedAt", "")
            yield vid, published[:10], item["snippet"].get("title", "")
        token = page.get("nextPageToken")
        if not token:
            return


def known_ids(*paths: Path) -> set:
    ids = set()
    for path in paths:
        if path.is_file():
            ids.update(VIDEO_ID_RE.findall(path.read_text()))
    return ids


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--env-file", type=Path, help="KEY=VALUE file to load (chmod 600, outside the repo)")
    ap.add_argument("--since", help="only videos published on or after YYYY-MM-DD")
    ap.add_argument("--dry-run", action="store_true", help="print new URLs, write nothing")
    args = ap.parse_args()

    if args.env_file:
        load_env_file(args.env_file.expanduser())

    key = api_key()
    meetings = Path(os.environ.get("LAGO_VISTA_MEETINGS_DIR", "meetings")).expanduser()
    sources = meetings / "sources.txt"
    seen = known_ids(sources, meetings / "index.md")

    found = []
    for channel in channels():
        for vid, published, title in list_uploads(uploads_playlist(channel, key), key):
            if args.since:
                if not published:
                    continue  # no date (private or removed video): can't place it, skip
                if published < args.since:
                    break  # uploads playlist is newest first
            if vid in seen:
                continue
            seen.add(vid)
            # Titles are channel data, kept only as a comment for the reader.
            safe_title = " ".join(title.split())[:120]
            found.append((published, f"https://www.youtube.com/watch?v={vid}  # {published} {safe_title}"))

    found.sort()  # oldest first, so the archive fills in date order
    new = [line for _, line in found]
    if args.dry_run or not new:
        print("\n".join(new) if new else "no new videos")
        return
    meetings.mkdir(parents=True, exist_ok=True)
    with sources.open("a") as fh:
        fh.write("\n".join(new) + "\n")
    print(f"added {len(new)} video URL(s) to {sources}")


if __name__ == "__main__":
    main()
