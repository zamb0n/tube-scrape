"""API tests with yt-dlp stubbed out, so they run offline and fast."""

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tube_scrape import downloader
from tube_scrape.config import Settings
from tube_scrape.main import create_app
from tube_scrape.schemas import MediaKind, VideoInfo

VID = "jNQXAC9IVRw"
URL = f"https://youtu.be/{VID}"


def fake_info(video_id: str, settings: Settings) -> VideoInfo:
    if video_id == "unavailable":
        raise downloader.MediaError("Video unavailable")
    return VideoInfo(
        id=video_id,
        url=f"https://www.youtube.com/watch?v={video_id}",
        title="Test Video",
        channel="Tester",
        duration=212,
        heights=[1080, 720, 360],
    )


def fake_download(url: str, opts: dict) -> Path:
    out_dir = Path(opts["paths"]["home"])
    hook = opts["progress_hooks"][0]
    for done in (0, 50, 100):
        hook(
            {"status": "downloading", "filename": "x", "downloaded_bytes": done, "total_bytes": 100}
        )
    path = out_dir / "Test Video [jNQXAC9IVRw].mp4"
    path.write_bytes(b"fake-media")
    return path


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "fetch_info", fake_info)
    monkeypatch.setattr(downloader, "run_download", fake_download)
    settings = Settings(download_dir=tmp_path / "dl", _env_file=None)
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as c:
        yield c


def wait_for(client: TestClient, job_id: str, status: str, timeout: float = 5.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = next(j for j in client.get("/api/jobs").json() if j["id"] == job_id)
        if job["status"] == status:
            return job
        time.sleep(0.02)
    raise AssertionError(f"job never reached {status}: {job}")


def test_serves_ui_with_security_headers(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "tube" in res.text
    assert "default-src 'self'" in res.headers["content-security-policy"]


def test_rejects_untrusted_host(client):
    res = client.get("/api/health", headers={"host": "attacker.example"})
    assert res.status_code == 400


def test_info_happy_path(client):
    res = client.post("/api/info", json={"url": URL})
    assert res.status_code == 200
    assert res.json()["heights"] == [1080, 720, 360]


def test_info_rejects_non_youtube(client):
    res = client.post("/api/info", json={"url": "https://example.com/video"})
    assert res.status_code == 422
    assert "YouTube" in res.json()["detail"]


def test_full_download_flow(client):
    res = client.post("/api/jobs", json={"url": URL, "kind": "video", "quality": 720})
    assert res.status_code == 202
    job = res.json()
    assert job["label"] == "720p MP4"

    done = wait_for(client, job["id"], "completed")
    assert done["progress"] == 100
    assert done["filename"].endswith(".mp4")

    file_res = client.get(f"/api/jobs/{job['id']}/file")
    assert file_res.status_code == 200
    assert file_res.content == b"fake-media"
    assert "attachment" in file_res.headers["content-disposition"]

    assert client.delete(f"/api/jobs/{job['id']}").status_code == 204
    assert client.get(f"/api/jobs/{job['id']}/file").status_code == 404


def test_audio_request_ignores_quality(client):
    res = client.post(
        "/api/jobs", json={"url": URL, "kind": "audio", "quality": 1080, "audio_format": "flac"}
    )
    assert res.status_code == 202
    assert res.json()["label"] == "FLAC"


def test_invalid_payload(client):
    res = client.post("/api/jobs", json={"url": URL, "kind": "gif"})
    assert res.status_code == 422


def test_unknown_job(client):
    assert client.get("/api/jobs/nope/file").status_code == 404
    assert client.post("/api/jobs/nope/cancel").status_code == 404


def test_video_options_cap_height(tmp_path):
    from tube_scrape.schemas import DownloadRequest

    req = DownloadRequest(url=URL, kind=MediaKind.VIDEO, quality=720)
    opts = downloader.build_download_options(req, tmp_path, Settings(_env_file=None), id, id)
    assert "[height<=720]" in opts["format"]
    assert opts["merge_output_format"] == "mp4"
    assert opts["noplaylist"] is True


def test_audio_options_extract(tmp_path):
    from tube_scrape.schemas import AudioFormat, DownloadRequest

    req = DownloadRequest(url=URL, kind=MediaKind.AUDIO, audio_format=AudioFormat.MP3)
    opts = downloader.build_download_options(req, tmp_path, Settings(_env_file=None), id, id)
    keys = [p["key"] for p in opts["postprocessors"]]
    assert keys[0] == "FFmpegExtractAudio"
    assert opts["postprocessors"][0]["preferredcodec"] == "mp3"
