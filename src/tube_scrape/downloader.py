"""Thin, testable wrapper around the yt-dlp Python API."""

import os
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

import yt_dlp
from yt_dlp.utils import DownloadError

from .config import Settings
from .schemas import AudioFormat, DownloadRequest, MediaKind, VideoInfo
from .validation import canonical_url

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
# Straight, backtick and curly (U+2018/U+2019) apostrophes.
APOSTROPHES_RE = re.compile("['`" + chr(0x2018) + chr(0x2019) + "]")
UNSAFE_CHARS_RE = re.compile(r"[^A-Za-z0-9 _-]+")
MAX_STEM_LENGTH = 150
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)
}
# Lossy formats get a quality hint; lossless ones ignore it.
AUDIO_QUALITY = {AudioFormat.MP3: "0", AudioFormat.M4A: "0", AudioFormat.OPUS: "0"}
THUMBNAIL_EMBED_FORMATS = {AudioFormat.MP3, AudioFormat.M4A, AudioFormat.FLAC, AudioFormat.OPUS}

ProgressHook = Callable[[dict[str, Any]], None]


class MediaError(Exception):
    """A user-presentable failure from yt-dlp."""


def clean_error(exc: BaseException) -> str:
    msg = ANSI_RE.sub("", str(exc)).strip()
    msg = re.sub(r"^ERROR:\s*", "", msg)
    msg = re.sub(r"^\[youtube\]\s*[\w-]+:\s*", "", msg)
    return msg or "Unknown error from yt-dlp."


def safe_filename_stem(title: str, fallback: str) -> str:
    """Reduce a title to plain ASCII letters, digits, spaces, hyphens and underscores."""
    text = APOSTROPHES_RE.sub("", title)
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    text = UNSAFE_CHARS_RE.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip(" -_")[:MAX_STEM_LENGTH].rstrip(" -_")
    if not text:
        return fallback
    if text.upper() in WINDOWS_RESERVED:
        return f"{text}_"
    return text


def base_options(settings: Settings) -> dict[str, Any]:
    return {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "no_color": True,
        "noplaylist": True,
        "windowsfilenames": True,
        "js_runtimes": {name: {} for name in settings.js_runtime_list},
    }


def fetch_info(video_id: str, settings: Settings) -> VideoInfo:
    url = canonical_url(video_id)
    opts = base_options(settings) | {"skip_download": True}
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except DownloadError as exc:
        raise MediaError(clean_error(exc)) from exc

    if info.get("is_live"):
        raise MediaError("Live streams can't be downloaded while they're live.")
    duration = info.get("duration")
    limit = settings.max_duration_seconds
    if limit and duration and duration > limit:
        raise MediaError(f"Video is longer than the {limit // 60}-minute limit.")

    heights = sorted(
        {
            f["height"]
            for f in info.get("formats") or []
            if f.get("height") and f.get("vcodec") not in (None, "none")
        },
        reverse=True,
    )
    return VideoInfo(
        id=info["id"],
        url=url,
        title=info.get("title") or video_id,
        channel=info.get("channel") or info.get("uploader"),
        thumbnail=info.get("thumbnail"),
        duration=duration,
        view_count=info.get("view_count"),
        upload_date=info.get("upload_date"),
        heights=heights,
    )


def build_download_options(
    req: DownloadRequest,
    out_dir: Path,
    settings: Settings,
    progress_hook: ProgressHook,
    postprocessor_hook: ProgressHook,
) -> dict[str, Any]:
    opts = base_options(settings) | {
        # Raw names are only used during download; run_download renames to a safe name.
        "outtmpl": {"default": str(out_dir / "%(id)s.%(ext)s")},
        "paths": {"home": str(out_dir), "temp": str(out_dir)},
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
        "overwrites": True,
        "continuedl": False,
    }

    if req.kind is MediaKind.VIDEO:
        h = req.quality
        cap = f"[height<={h}]" if h else ""
        opts |= {
            "format": f"bv*{cap}+ba/b{cap}/bv*+ba/b",
            # Prefer the highest resolution, then MP4/M4A streams for compatibility.
            "format_sort": ["res", "ext:mp4:m4a"],
            "merge_output_format": "mp4",
            "postprocessors": [{"key": "FFmpegMetadata", "add_metadata": True}],
        }
    else:
        fmt = req.audio_format
        postprocessors: list[dict[str, Any]] = [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": fmt.value,
                "preferredquality": AUDIO_QUALITY.get(fmt, "0"),
            },
            {"key": "FFmpegMetadata", "add_metadata": True},
        ]
        if fmt in THUMBNAIL_EMBED_FORMATS:
            postprocessors.append({"key": "EmbedThumbnail"})
            opts["writethumbnail"] = True
        opts |= {"format": "bestaudio/best", "postprocessors": postprocessors}

    return opts


def run_download(url: str, opts: dict[str, Any]) -> Path:
    """Download synchronously and return the final file path."""
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
    except DownloadError as exc:
        raise MediaError(clean_error(exc)) from exc

    downloads = info.get("requested_downloads") or []
    path = Path(downloads[0]["filepath"]) if downloads else None
    if not path or not path.is_file():
        raise MediaError("Download finished but the output file is missing.")

    stem = safe_filename_stem(info.get("title") or "", fallback=info.get("id") or path.stem)
    final = path.with_name(f"{stem}{path.suffix}")
    if final != path:
        os.replace(path, final)
    return final
