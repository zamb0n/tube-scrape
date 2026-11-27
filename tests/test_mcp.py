"""MCP server tests with yt-dlp stubbed out, so they run offline and fast."""

import asyncio
from pathlib import Path

import pytest

from tube_scrape import downloader, mcp_server
from tube_scrape.config import Settings
from tube_scrape.schemas import MediaKind, VideoInfo
from tube_scrape.validation import InvalidURLError

VID = "jNQXAC9IVRw"
URL = f"https://youtu.be/{VID}"


def fake_info(video_id: str, settings: Settings) -> VideoInfo:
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
    path = out_dir / f"Test Video [{VID}].mp4"
    path.write_bytes(b"fake-media")
    return path


@pytest.fixture
def stubbed(tmp_path, monkeypatch):
    monkeypatch.setattr(downloader, "fetch_info", fake_info)
    monkeypatch.setattr(downloader, "run_download", fake_download)
    monkeypatch.setenv("TUBE_MCP_DOWNLOAD_DIR", str(tmp_path / "mcp-dl"))
    return tmp_path / "mcp-dl"


def test_video_info(stubbed):
    info = mcp_server.video_info(URL)
    assert info["title"] == "Test Video"
    assert info["heights"] == [1080, 720, 360]


def test_video_info_rejects_non_youtube(stubbed):
    with pytest.raises(InvalidURLError):
        mcp_server.video_info("https://example.com/watch?v=abc")


def test_download_returns_file_metadata(stubbed):
    result = mcp_server.download(URL, MediaKind.VIDEO, quality=720)
    assert result["title"] == "Test Video"
    assert result["filename"].endswith(".mp4")
    assert Path(result["path"]).is_file()
    assert result["size_bytes"] == len(b"fake-media")
    assert Path(result["path"]).parent == stubbed


def test_output_dir_created_on_demand(stubbed):
    assert not stubbed.exists()
    mcp_server.output_dir()
    assert stubbed.is_dir()


def test_server_exposes_expected_tools():
    server = mcp_server.create_server()
    tools = asyncio.run(server.list_tools())
    assert {t.name for t in tools} == {
        "get_video_info",
        "download_video",
        "download_audio",
        "list_downloads",
    }
