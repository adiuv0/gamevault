"""The viewer's full-size JPEG: HDR on HDR screens, the Natural SDR picture elsewhere."""

import io
from pathlib import Path

import imagecodecs
import numpy as np
import pytest
from PIL import Image, ImageCms

from backend.services import hdr_processor, image_processor

ISO_GAIN_MAP = b"urn:iso:std:iso:ts:21496:-1"
SDR_WHITE = 203 / 80  # scRGB, for a picture whose bright parts sit at 203 nits


def _scene(lamp_nits: float = 1624.0) -> np.ndarray:
    """A grey ramp up to SDR white, with a lamp in the corner covering 0.4% of it."""
    rgb = np.linspace(0, SDR_WHITE, 640, dtype=np.float32)[None, :, None].repeat(360, 0).repeat(3, 2)
    rgb[:24, :40] = lamp_nits / 80
    return rgb


def _write_jxr(path: Path, rgb: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    rgba = np.concatenate([rgb, np.ones_like(rgb[..., :1])], axis=2)
    path.write_bytes(imagecodecs.jpegxr_encode(rgba.astype(np.float16), level=100))
    return path


def _encode(rgb: np.ndarray, exposure: float = 1.0) -> bytes | None:
    sdr = hdr_processor.to_8bit_srgb(hdr_processor.tone_map(rgb, "natural", exposure))
    return hdr_processor.encode_hdr_jpeg(rgb, sdr, exposure)


def _hdr(data: bytes) -> np.ndarray:
    """What an HDR screen shows: linear light where 1.0 is SDR white."""
    return imagecodecs.ultrahdr_decode(data)[..., :3].astype(np.float32)


def _sdr(data: bytes) -> np.ndarray:
    """What every other screen shows, as linear light."""
    return hdr_processor._srgb_eotf(np.asarray(Image.open(io.BytesIO(data)).convert("RGB")) / 255)


@pytest.fixture
def looks(monkeypatch):
    """Choose the saved tone-map settings."""
    def choose(algorithm: str = "natural", exposure: float = 1.0) -> None:
        monkeypatch.setattr(
            image_processor, "_tone_map_cache", {"algorithm": algorithm, "exposure": exposure}
        )
    choose()
    return choose


def test_only_highlights_are_brighter_in_hdr():
    scene = _scene()
    data = _encode(scene)
    assert ISO_GAIN_MAP in data
    hdr, sdr = _hdr(data), _sdr(data)
    assert hdr.shape == scene.shape
    # Away from the edges, where JPEG blocks mix the lamp with what surrounds it.
    lamp, middle = np.s_[4:16, 4:24], np.s_[100:300, 100:360]
    assert sdr[lamp].mean() == pytest.approx(1.0, abs=0.02)
    assert hdr[lamp].mean() == pytest.approx(8.0, rel=0.05)  # 1,624 nits is 8 times 203
    np.testing.assert_allclose(hdr[middle], sdr[middle], atol=0.02)
    np.testing.assert_allclose(sdr[middle], scene[middle] / SDR_WHITE, atol=0.02)


def test_sdr_part_is_the_thumbnails_picture_with_the_right_colour_label():
    red = _scene()
    red[200:, :, 1:] *= 0.1
    base = Image.open(io.BytesIO(_encode(red))).convert("RGB")
    # A browser goes by the profile: values meant for another one would look pale or garish.
    profile = ImageCms.ImageCmsProfile(io.BytesIO(base.info["icc_profile"]))
    shown = np.asarray(ImageCms.profileToProfile(base, profile, ImageCms.createProfile("sRGB")))
    thumbnail = hdr_processor.to_8bit_srgb(hdr_processor.tone_map(red))
    area = np.s_[240:340, 80:400]
    np.testing.assert_allclose(shown[area].astype(int), thumbnail[area].astype(int), atol=6)


def test_hdr_keeps_colours_outside_srgb():
    green = np.array([0.0, 1.0, 0.0], np.float32) @ hdr_processor._TO_BT709["p3"].T
    assert green.min() < 0  # Display P3 green is outside sRGB
    scene = _scene()
    scene[200:] = green * SDR_WHITE * 3
    hdr = _hdr(_encode(scene))[240:340, 80:560].mean((0, 1))
    white = hdr_processor._natural_levels(scene, 1.0).scale
    assert hdr[1] == pytest.approx(3 * SDR_WHITE * white, rel=0.03)
    assert max(hdr[0], hdr[2]) < 0.12 * hdr[1]  # sRGB green would have 18% red here


def test_exposure_moves_both_versions():
    middle = np.s_[100:300, 100:200]
    normal, brighter = (_encode(_scene(), exposure) for exposure in (1.0, 2.0))
    for view in (_hdr, _sdr):
        assert view(brighter)[middle].mean() == pytest.approx(2 * view(normal)[middle].mean(), rel=0.05)


def test_broken_and_out_of_gamut_values_are_harmless():
    scene = _scene()
    scene[100, 100] = (np.nan, -5, 2)
    assert np.isfinite(_hdr(_encode(scene))).all()


def test_a_picture_without_highlights_stays_an_ordinary_jpeg():
    assert _encode(np.full((64, 64, 3), 0.5, np.float32)) is None
    assert _encode(np.zeros((64, 64, 3), np.float32)) is None


def test_only_the_viewers_picture_of_a_capture_is_hdr(tmp_path, monkeypatch, looks):
    monkeypatch.setattr(image_processor.settings, "thumbnail_dir", tmp_path / "cache")
    source = _write_jxr(tmp_path / "lamp.jxr", _scene())
    small, medium, preview, _ = image_processor.generate_thumbnails_with_hash(source, "Lumen", "lamp")
    name = Path(preview).name
    pictures = {path.parent.name: path.read_bytes() for path in (tmp_path / "cache").rglob(name)}
    assert len(pictures) == 4
    assert [folder for folder, data in pictures.items() if ISO_GAIN_MAP in data] == ["full"]
    assert Image.open(io.BytesIO(pictures["full"])).size == (640, 360)

    # Made on demand when missing, it comes out the same.
    again = tmp_path / "again.jpg"
    assert image_processor.generate_full_render(source, again)
    assert again.read_bytes() == pictures["full"]


@pytest.mark.parametrize("algorithm", ["reinhard", "aces", "clip"])
def test_the_other_looks_stay_sdr(tmp_path, looks, algorithm):
    looks(algorithm)
    source = _write_jxr(tmp_path / "lamp.jxr", _scene())
    assert image_processor.generate_full_render(source, tmp_path / "full.jpg")
    assert ISO_GAIN_MAP not in (tmp_path / "full.jpg").read_bytes()


def test_a_failing_hdr_encoder_still_gives_the_sdr_picture(tmp_path, monkeypatch, looks):
    def fail(*_, **__):
        raise RuntimeError("no HDR today")

    source = _write_jxr(tmp_path / "lamp.jxr", _scene())
    monkeypatch.setattr(hdr_processor, "encode_hdr_jpeg", fail)
    assert image_processor.generate_full_render(source, tmp_path / "full.jpg")
    with Image.open(tmp_path / "full.jpg") as image:
        assert (image.format, image.size) == ("JPEG", (640, 360))
    assert not list(tmp_path.glob("*.tmp"))
