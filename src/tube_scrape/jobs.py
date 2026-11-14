"""In-memory download job tracking with a bounded worker pool."""

import logging
import shutil
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from yt_dlp.utils import DownloadCancelled

from . import downloader
from .config import Settings
from .schemas import DownloadRequest, JobStatus, JobView, MediaKind, VideoInfo

log = logging.getLogger(__name__)

POSTPROCESSOR_LABELS = {
    "Merger": "Merging streams",
    "FFmpegExtractAudio": "Converting audio",
    "FFmpegMetadata": "Writing metadata",
    "EmbedThumbnail": "Embedding cover art",
    "MoveFiles": "Finalising",
}


@dataclass
class Job:
    request: DownloadRequest
    info: VideoInfo
    directory: Path
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    created_at: float = field(default_factory=time.time)
    status: JobStatus = JobStatus.QUEUED
    stage: str | None = None
    progress: float = 0.0
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    file_path: Path | None = None
    error: str | None = None
    finished_at: float | None = None
    version: int = 0
    cancel_event: threading.Event = field(default_factory=threading.Event)
    future: Future[None] | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _streams: list[str] = field(default_factory=list)

    @property
    def label(self) -> str:
        if self.request.kind is MediaKind.AUDIO:
            return self.request.audio_format.value.upper()
        return f"{self.request.quality}p MP4" if self.request.quality else "Best MP4"

    def update(self, **changes: Any) -> None:
        with self._lock:
            for key, value in changes.items():
                setattr(self, key, value)
            if "status" in changes and changes["status"].is_terminal:
                self.finished_at = time.time()
            self.version += 1

    def view(self) -> JobView:
        with self._lock:
            return JobView(
                id=self.id,
                video_id=self.info.id,
                title=self.info.title,
                thumbnail=self.info.thumbnail,
                kind=self.request.kind,
                label=self.label,
                status=self.status,
                stage=self.stage,
                progress=round(self.progress, 1),
                downloaded_bytes=self.downloaded_bytes,
                total_bytes=self.total_bytes,
                speed=self.speed,
                eta=self.eta,
                filename=self.file_path.name if self.file_path else None,
                filesize=self.file_path.stat().st_size if self.file_path else None,
                error=self.error,
                created_at=self.created_at,
            )

    # yt-dlp hooks (called from the worker thread) ---------------------------

    def on_progress(self, d: dict[str, Any]) -> None:
        if self.cancel_event.is_set():
            raise DownloadCancelled("Cancelled by user")
        if d.get("status") != "downloading":
            return

        filename = d.get("filename", "")
        if filename not in self._streams:
            self._streams.append(filename)
        stream_no = self._streams.index(filename) + 1

        if self.request.kind is MediaKind.AUDIO:
            stage = "Downloading audio"
        else:
            stage = f"Downloading stream {stream_no}"

        done = d.get("downloaded_bytes") or 0
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        self.update(
            status=JobStatus.DOWNLOADING,
            stage=stage,
            progress=min(done / total * 100, 100.0) if total else self.progress,
            downloaded_bytes=done,
            total_bytes=int(total) if total else None,
            speed=d.get("speed"),
            eta=d.get("eta"),
        )

    def on_postprocess(self, d: dict[str, Any]) -> None:
        if d.get("status") == "started":
            name = d.get("postprocessor", "")
            self.update(
                status=JobStatus.PROCESSING,
                stage=POSTPROCESSOR_LABELS.get(name, "Processing"),
                progress=100.0,
                speed=None,
                eta=None,
            )


class JobManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.root = settings.download_dir.resolve()
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._executor = ThreadPoolExecutor(
            max_workers=settings.max_concurrent_downloads, thread_name_prefix="download"
        )

    def start(self) -> None:
        # Leftovers from a previous run are unreachable (jobs live in memory), so purge them.
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True, exist_ok=True)

    def shutdown(self) -> None:
        for job in self.list():
            job.cancel_event.set()
        self._executor.shutdown(wait=False, cancel_futures=True)

    def submit(self, request: DownloadRequest, info: VideoInfo) -> Job:
        job_id = uuid.uuid4().hex
        job = Job(id=job_id, request=request, info=info, directory=self.root / job_id)
        with self._lock:
            self._jobs[job.id] = job
        job.future = self._executor.submit(self._run, job)
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created_at)

    def cancel(self, job_id: str) -> Job | None:
        job = self.get(job_id)
        if job is None:
            return None
        job.cancel_event.set()
        if job.future and job.future.cancel():
            job.update(status=JobStatus.CANCELLED, stage=None)
        return job

    def remove(self, job_id: str) -> bool:
        job = self.cancel(job_id)
        if job is None:
            return False
        with self._lock:
            self._jobs.pop(job_id, None)
        if job.status.is_terminal:
            shutil.rmtree(job.directory, ignore_errors=True)
        # Otherwise the worker cleans up when it observes the cancellation.
        return True

    def purge_expired(self) -> int:
        cutoff = time.time() - self.settings.job_ttl_seconds
        expired = [j.id for j in self.list() if j.finished_at and j.finished_at < cutoff]
        for job_id in expired:
            self.remove(job_id)
        return len(expired)

    def _run(self, job: Job) -> None:
        if job.cancel_event.is_set():
            job.update(status=JobStatus.CANCELLED, stage=None)
            return

        job.directory.mkdir(parents=True, exist_ok=True)
        job.update(status=JobStatus.DOWNLOADING, stage="Starting")
        opts = downloader.build_download_options(
            job.request, job.directory, self.settings, job.on_progress, job.on_postprocess
        )
        try:
            path = downloader.run_download(job.info.url, opts)
        except (DownloadCancelled, downloader.MediaError) as exc:
            if job.cancel_event.is_set():
                job.update(status=JobStatus.CANCELLED, stage=None, speed=None, eta=None)
            else:
                job.update(status=JobStatus.FAILED, stage=None, error=str(exc))
        except Exception:
            log.exception("Unexpected failure in job %s", job.id)
            job.update(status=JobStatus.FAILED, stage=None, error="Unexpected server error.")
        else:
            job.update(status=JobStatus.COMPLETED, stage=None, progress=100.0, file_path=path)

        if job.status is not JobStatus.COMPLETED or self.get(job.id) is None:
            shutil.rmtree(job.directory, ignore_errors=True)
