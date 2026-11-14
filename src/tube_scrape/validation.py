"""Strict YouTube URL validation.

Every URL is reduced to a canonical single-video watch URL before it reaches
yt-dlp, so arbitrary sites, playlists, and odd query params are never processed.
"""

import re
from urllib.parse import parse_qs, urlsplit

MAX_URL_LENGTH = 2048
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")

YOUTUBE_HOSTS = frozenset(
    {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtube-nocookie.com",
        "www.youtube-nocookie.com",
    }
)
SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})
PATH_PREFIXES = ("shorts", "embed", "live", "v", "e")


class InvalidURLError(ValueError):
    """Raised when input is not a recognisable YouTube video URL."""


def extract_video_id(raw: str) -> str:
    raw = (raw or "").strip()
    if not raw:
        raise InvalidURLError("Please enter a YouTube URL.")
    if len(raw) > MAX_URL_LENGTH:
        raise InvalidURLError("That URL is too long.")
    if VIDEO_ID_RE.fullmatch(raw):
        return raw
    if "://" not in raw:
        raw = f"https://{raw}"

    try:
        parts = urlsplit(raw)
    except ValueError as exc:
        raise InvalidURLError("That doesn't look like a valid URL.") from exc

    if parts.scheme not in {"http", "https"}:
        raise InvalidURLError("Only http(s) URLs are supported.")

    host = (parts.hostname or "").lower()
    segments = [s for s in parts.path.split("/") if s]
    video_id: str | None = None

    if host in SHORT_HOSTS:
        video_id = segments[0] if segments else None
    elif host in YOUTUBE_HOSTS:
        if segments[:1] == ["watch"]:
            video_id = parse_qs(parts.query).get("v", [None])[0]
        elif len(segments) >= 2 and segments[0] in PATH_PREFIXES:
            video_id = segments[1]
    else:
        raise InvalidURLError("Only YouTube URLs are supported.")

    if not video_id or not VIDEO_ID_RE.fullmatch(video_id):
        raise InvalidURLError("Couldn't find a video ID in that URL.")
    return video_id


def canonical_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"
