"""MCP server exposing the downloader to AI models over stdio.

Reuses the same strict URL validation and yt-dlp wrapper as the web UI, but
downloads block until finished and files persist in a separate directory
(``TUBE_MCP_DOWNLOAD_DIR``, default ``~/Downloads/tube-scrape``) instead of the
web app's self-cleaning working dir.
"""

import os
from pathlib import Path
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer
    from mcp.server.mcpserver.exceptions import ToolError
except ImportError:  # pragma: no cover
    MCPServer = None
    ToolError = Exception

from . import downloader
from .config import get_settings
from .schemas import AudioFormat, DownloadRequest, MediaKind
from .validation import InvalidURLError, canonical_url, extract_video_id

INSTRUCTIONS = (
    "Download YouTube videos (MP4) or audio (MP3/M4A/Opus/FLAC/WAV) to the local disk. "
    "Call get_video_info first to check a video's title, duration and available "
    "resolutions; download tools block until the file is ready and return its path. "
    "Requires FFmpeg and a JS runtime (Deno or Node) on PATH, like the web UI."
)


def output_dir() -> Path:
    raw = os.environ.get("TUBE_MCP_DOWNLOAD_DIR")
    path = Path(raw).expanduser() if raw else Path.home() / "Downloads" / "tube-scrape"
    path.mkdir(parents=True, exist_ok=True)
    return path


def video_info(url: str) -> dict[str, Any]:
    return downloader.fetch_info(extract_video_id(url), get_settings()).model_dump()


def download(
    url: str,
    kind: MediaKind,
    *,
    quality: int | None = None,
    audio_format: AudioFormat = AudioFormat.MP3,
) -> dict[str, Any]:
    settings = get_settings()
    video_id = extract_video_id(url)
    # fetch_info also enforces the live-stream and duration limits.
    info = downloader.fetch_info(video_id, settings)
    req = DownloadRequest(
        url=canonical_url(video_id), kind=kind, quality=quality, audio_format=audio_format
    )
    opts = downloader.build_download_options(
        req, output_dir(), settings, lambda _: None, lambda _: None
    )
    path = downloader.run_download(req.url, opts)
    return {
        "title": info.title,
        "channel": info.channel,
        "duration_seconds": info.duration,
        "path": str(path),
        "filename": path.name,
        "size_bytes": path.stat().st_size,
    }


def create_server() -> "MCPServer":
    if MCPServer is None:
        raise SystemExit("The MCP extra isn't installed. Run: uv sync --extra mcp")
    mcp = MCPServer("tube-scrape", instructions=INSTRUCTIONS)

    def run(fn, *args: Any, **kwargs: Any) -> Any:
        """Surface expected failures to the model instead of a masked server error."""
        try:
            return fn(*args, **kwargs)
        except (InvalidURLError, downloader.MediaError) as exc:
            raise ToolError(str(exc)) from exc

    @mcp.tool()
    def get_video_info(url: str) -> dict[str, Any]:
        """Look up a YouTube video's metadata without downloading anything.

        Accepts any YouTube link form (watch, youtu.be, shorts, embed) or a bare
        11-character video id. Returns the title, channel, duration in seconds,
        view count, upload date (YYYYMMDD) and available video heights
        (highest first). Only single videos are supported — never playlists.
        """
        return run(video_info, url)

    @mcp.tool()
    def download_video(url: str, max_height: int | None = None) -> dict[str, Any]:
        """Download a YouTube video as an MP4 file and return its local path.

        Blocks until the download and merge are finished, which can take a
        while for long or high-resolution videos. ``max_height`` caps the
        resolution (e.g. 1080); omit it for the best available. Re-downloading
        the same video overwrites the existing file.
        """
        return run(download, url, MediaKind.VIDEO, quality=max_height)

    @mcp.tool()
    def download_audio(url: str, audio_format: AudioFormat = AudioFormat.MP3) -> dict[str, Any]:
        """Extract a YouTube video's audio track and return the local file path.

        Blocks until the download and conversion are finished. Formats: mp3
        (universal), m4a (AAC), opus (smallest), flac (lossless), wav (raw).
        Re-downloading the same video overwrites the existing file.
        """
        return run(download, url, MediaKind.AUDIO, audio_format=audio_format)

    @mcp.tool()
    def list_downloads() -> list[dict[str, Any]]:
        """List files already downloaded to the output directory, newest first."""
        files = [p for p in output_dir().iterdir() if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return [
            {"filename": p.name, "path": str(p), "size_bytes": p.stat().st_size} for p in files
        ]

    return mcp


def main() -> None:
    create_server().run()


if __name__ == "__main__":
    main()
