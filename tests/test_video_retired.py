import pytest
import videos


def test_uncached_video_stops_with_clear_message(tmp_path):
    img = tmp_path / "a.jpg"
    img.write_bytes(b"not-a-real-image")
    with pytest.raises(videos.VideoError, match="提供が終わった"):
        videos.generate(img, "動き", "wide", tmp_path / "out.mp4", log=lambda *_: None)
    assert not (tmp_path / "out.mp4").exists()
