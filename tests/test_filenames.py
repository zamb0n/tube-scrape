import pytest

from tube_scrape import downloader
from tube_scrape.downloader import safe_filename_stem

VID = "jNQXAC9IVRw"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Me at the zoo", "Me at the zoo"),
        ("Rock/Pop - Live At The Venue (Official)", "Rock Pop - Live At The Venue Official"),
        ("Don't Forget To Subscribe", "Dont Forget To Subscribe"),
        ("Don’t Panic", "Dont Panic"),
        ("Chloé — Café Déjà Vu", "Chloe Cafe Deja Vu"),
        ('What?! <Live> "2024" | 4K * HDR', "What Live 2024 4K HDR"),
        ("🔥 Top 10 🔥", "Top 10"),
        ("  --__ spaced   out __--  ", "spaced out"),
        ("snake_case-and-kebab", "snake_case-and-kebab"),
        ("ｆｕｌｌｗｉｄｔｈ", "fullwidth"),
        ("CON", "CON_"),
        ("nul", "nul_"),
    ],
)
def test_strips_special_characters(title, expected):
    assert safe_filename_stem(title, VID) == expected


@pytest.mark.parametrize("title", ["", "日本語のタイトル", "!!!???", "🎵🎵🎵"])
def test_falls_back_to_video_id(title):
    assert safe_filename_stem(title, VID) == VID


def test_truncates_long_titles_cleanly():
    stem = safe_filename_stem("word " * 100, VID)
    assert len(stem) <= downloader.MAX_STEM_LENGTH
    assert not stem.endswith(" ")


def test_run_download_renames_output(tmp_path, monkeypatch):
    raw = tmp_path / f"{VID}.mp3"

    class FakeYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, url, download):
            raw.write_bytes(b"audio")
            return {
                "id": VID,
                "title": "Rock & Roll: The “Best” Hits!",
                "requested_downloads": [{"filepath": str(raw)}],
            }

    monkeypatch.setattr(downloader.yt_dlp, "YoutubeDL", FakeYDL)
    final = downloader.run_download("https://www.youtube.com/watch?v=" + VID, {})

    assert final.name == "Rock Roll The Best Hits.mp3"
    assert final.read_bytes() == b"audio"
    assert not raw.exists()
