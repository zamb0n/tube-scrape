import asyncio
import contextlib
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__, downloader
from .config import Settings, get_settings
from .jobs import Job, JobManager
from .schemas import DownloadRequest, InfoRequest, JobStatus, JobView, VideoInfo
from .validation import InvalidURLError, extract_video_id

log = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"
INFO_CACHE_TTL = 600
CLEANUP_INTERVAL = 60
SSE_POLL_INTERVAL = 0.4
SSE_KEEPALIVE = 15

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data: https://*.ytimg.com; "
        "style-src 'self'; script-src 'self'; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "DENY",
}


class InfoCache:
    """Tiny TTL cache so a preview followed by a download doesn't hit YouTube twice."""

    def __init__(self, ttl: float) -> None:
        self.ttl = ttl
        self._items: dict[str, tuple[float, VideoInfo]] = {}

    def get(self, key: str) -> VideoInfo | None:
        hit = self._items.get(key)
        if hit and time.monotonic() - hit[0] < self.ttl:
            return hit[1]
        self._items.pop(key, None)
        return None

    def put(self, key: str, value: VideoInfo) -> None:
        self._items[key] = (time.monotonic(), value)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    manager = JobManager(settings)
    cache = InfoCache(INFO_CACHE_TTL)

    async def cleanup_loop() -> None:
        while True:
            await asyncio.sleep(CLEANUP_INTERVAL)
            if removed := manager.purge_expired():
                log.info("Purged %d expired job(s)", removed)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        manager.start()
        task = asyncio.create_task(cleanup_loop())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            manager.shutdown()

    app = FastAPI(title="tube-scrape", version=__version__, lifespan=lifespan)
    app.state.manager = manager

    # Blocks DNS-rebinding attacks from web pages targeting this local server.
    app.add_middleware(
        TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1", "[::1]", settings.host]
    )

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        return response

    async def resolve_info(url: str) -> VideoInfo:
        try:
            video_id = extract_video_id(url)
        except InvalidURLError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        if cached := cache.get(video_id):
            return cached
        try:
            info = await run_in_threadpool(downloader.fetch_info, video_id, settings)
        except downloader.MediaError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        cache.put(video_id, info)
        return info

    def get_job(job_id: str) -> Job:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Download not found.")
        return job

    @app.get("/api/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    @app.post("/api/info")
    async def info(body: InfoRequest) -> VideoInfo:
        return await resolve_info(body.url)

    @app.get("/api/jobs")
    async def list_jobs() -> list[JobView]:
        return [job.view() for job in manager.list()]

    @app.post("/api/jobs", status_code=status.HTTP_202_ACCEPTED)
    async def create_job(body: DownloadRequest) -> JobView:
        video = await resolve_info(body.url)
        return manager.submit(body, video).view()

    @app.get("/api/jobs/events")
    async def job_events(request: Request) -> StreamingResponse:
        """Server-Sent Events stream of the full job list, pushed whenever it changes."""

        async def stream() -> AsyncIterator[str]:
            last_state: tuple = ()
            last_sent = 0.0
            yield "retry: 2000\n\n"
            while not await request.is_disconnected():
                jobs = manager.list()
                state = tuple((j.id, j.version) for j in jobs)
                now = time.monotonic()
                if state != last_state:
                    payload = json.dumps([j.view().model_dump(mode="json") for j in jobs])
                    yield f"event: jobs\ndata: {payload}\n\n"
                    last_state, last_sent = state, now
                elif now - last_sent > SSE_KEEPALIVE:
                    yield ": keepalive\n\n"
                    last_sent = now
                await asyncio.sleep(SSE_POLL_INTERVAL)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> JobView:
        get_job(job_id)
        return manager.cancel(job_id).view()

    @app.delete("/api/jobs/{job_id}", status_code=status.HTTP_204_NO_CONTENT)
    async def delete_job(job_id: str) -> None:
        if not manager.remove(job_id):
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Download not found.")

    @app.get("/api/jobs/{job_id}/file")
    async def download_file(job_id: str) -> FileResponse:
        job = get_job(job_id)
        path = job.file_path
        if job.status is not JobStatus.COMPLETED or path is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "File isn't ready yet.")
        resolved = path.resolve()
        if not resolved.is_relative_to(manager.root) or not resolved.is_file():
            raise HTTPException(status.HTTP_410_GONE, "File is no longer available.")
        return FileResponse(resolved, filename=resolved.name)

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app
