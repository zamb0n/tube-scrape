# tube·scrape

A local, browser-based YouTube downloader. Paste a link, pick **Video** (MP4, up to 8K) or
**Audio** (MP3 / M4A / Opus / FLAC / WAV), and watch the download's progress live.

The interface is a plain HTML/CSS/JS page served by a small FastAPI server that runs on your
machine and does the downloading with [yt-dlp](https://github.com/yt-dlp/yt-dlp).
A page on its own can't download from YouTube (CORS and stream signature protection block
it), so the server is required.

## Requirements

- Python 3.11+ and [uv](https://docs.astral.sh/uv/)
- [FFmpeg](https://ffmpeg.org/) on your `PATH` (to merge video and audio streams and convert audio)
- A JavaScript runtime that yt-dlp can use to solve YouTube's challenges:
  [Deno](https://deno.com/) (recommended) or Node.js

## Run

```bash
uv sync
uv run tube-scrape            # opens http://127.0.0.1:8000
uv run tube-scrape --no-browser --port 9000
```

Tips: press <kbd>/</kbd> to focus the URL box. Pasting a YouTube link fetches its details right
away, and `http://127.0.0.1:8000/?url=<youtube-link>` pre-fills the box.

## Configuration

Set environment variables or create a `.env` file (see [.env.example](.env.example)):

| Variable | Default | Purpose |
| --- | --- | --- |
| `TUBE_HOST` / `TUBE_PORT` | `127.0.0.1` / `8000` | Bind address |
| `TUBE_DOWNLOAD_DIR` | `downloads` | Working dir for files (emptied at startup) |
| `TUBE_MAX_CONCURRENT_DOWNLOADS` | `2` | Worker pool size |
| `TUBE_JOB_TTL_SECONDS` | `3600` | Finished files are deleted after this |
| `TUBE_MAX_DURATION_SECONDS` | `14400` | Reject longer videos (`0` = no limit) |
| `TUBE_JS_RUNTIMES` | `deno,node` | JS runtimes yt-dlp may use |

## How it works

```
browser ──POST /api/info────────▶ FastAPI ──▶ yt-dlp (metadata)
        ──POST /api/jobs────────▶ JobManager ──▶ thread pool ──▶ yt-dlp + ffmpeg
        ◀──SSE /api/jobs/events── live progress for every job
        ──GET  /api/jobs/{id}/file─▶ finished file (Content-Disposition: attachment)
```

| Path | Role |
| --- | --- |
| `src/tube_scrape/validation.py` | Strict URL parsing that reduces any link to a single-video URL |
| `src/tube_scrape/downloader.py` | yt-dlp option building and calls |
| `src/tube_scrape/jobs.py` | Thread-safe job state, cancellation, cleanup |
| `src/tube_scrape/main.py` | API routes, SSE, security headers, static UI |
| `src/tube_scrape/static/` | The HTML UI (no build step) |

### Security notes

- The server only listens on localhost by default. A trusted-host check blocks DNS-rebinding
  attacks from other web pages.
- Only YouTube video URLs are accepted. Each one is rewritten to
  `https://www.youtube.com/watch?v=<id>` before it reaches yt-dlp, so playlists and other
  sites are never fetched.
- yt-dlp is called through its Python API, never a shell, so there is no command injection.
- A strict CSP is set and the UI never uses `innerHTML` with remote data.
- Files are only served from inside the download directory, and each job gets its own folder.

## MCP server (for AI models)

An optional [MCP](https://modelcontextprotocol.io/) server exposes the downloader as tools
(`get_video_info`, `download_video`, `download_audio`, `list_downloads`) over stdio, so AI
agents like Claude can use it. It shares the web app's strict URL validation and yt-dlp
wrapper, but saves files to `TUBE_MCP_DOWNLOAD_DIR` (default `~/Downloads/tube-scrape`)
and never deletes them.

```bash
uv sync --extra mcp
uv run --extra mcp tube-scrape-mcp        # stdio transport; run it from an MCP client
```

Claude Code picks the server up automatically from this repo's [.mcp.json](.mcp.json).
For other clients, register the command above. Download tools block until the file is
ready and return its path.

## Development

```bash
uv run pytest        # offline: yt-dlp is stubbed
uv run ruff check .
uv run ruff format .
```

Keep yt-dlp up to date, because YouTube changes often: `uv lock --upgrade-package yt-dlp && uv sync`.

## License & legal

Released under the [MIT License](LICENSE). This is for personal use with content you have
the right to download. Respect copyright and YouTube's Terms of Service.
