from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field, model_validator


class MediaKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


class AudioFormat(StrEnum):
    MP3 = "mp3"
    M4A = "m4a"
    OPUS = "opus"
    FLAC = "flac"
    WAV = "wav"


class JobStatus(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_terminal(self) -> bool:
        return self in {JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED}


class InfoRequest(BaseModel):
    url: str = Field(max_length=2048)


class VideoInfo(BaseModel):
    id: str
    url: str
    title: str
    channel: str | None = None
    thumbnail: str | None = None
    duration: int | None = None
    view_count: int | None = None
    upload_date: str | None = None
    heights: list[int] = Field(description="Available video heights, highest first.")


class DownloadRequest(BaseModel):
    url: str = Field(max_length=2048)
    kind: MediaKind
    # Max video height; None means best available. Ignored for audio.
    quality: int | None = Field(default=None, ge=144, le=4320)
    audio_format: AudioFormat = AudioFormat.MP3

    @model_validator(mode="after")
    def _drop_irrelevant(self) -> "DownloadRequest":
        if self.kind is MediaKind.AUDIO:
            self.quality = None
        return self


class JobView(BaseModel):
    id: str
    video_id: str
    title: str
    thumbnail: str | None
    kind: MediaKind
    label: str
    status: JobStatus
    stage: str | None = None
    progress: float = 0.0
    downloaded_bytes: int | None = None
    total_bytes: int | None = None
    speed: float | None = None
    eta: int | None = None
    filename: str | None = None
    filesize: int | None = None
    error: str | None = None
    created_at: float


class ErrorResponse(BaseModel):
    detail: str
    kind: Literal["error"] = "error"
