"""Reading HDR and 16-bit PNGs correctly, the natural tone map, and redoing a library."""

import asyncio
import struct
import zlib
from pathlib import Path

import imagecodecs
import numpy as np
import pytest
from PIL import Image

from backend.services import hdr_processor, hdr_redo_service

# ── Building PNGs ────────────────────────────────────────────────────────────

BT2020_CHRM = struct.pack(">8I", 31270, 32900, 70800, 29200, 17000, 79700, 13100, 4600)
CLLI = struct.pack(">2I", 10_000_000, 2_000_000)


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def _icc(name: bytes, cicp: bytes | None = None) -> bytes:
    """An iCCP chunk whose profile has a cicp tag, like the ones Special K writes."""
    entries = b"" if cicp is None else b"cicp" + struct.pack(">2I", 144, 12)
    profile = b"\0" * 128 + struct.pack(">I", bool(cicp)) + entries
    if cicp is not None:
        profile += b"cicp\0\0\0\0" + cicp
    return name + b"\0\0" + zlib.compress(profile)


def _write_png(path: Path, values: np.ndarray, *chunks: tuple[bytes, bytes]) -> Path:
    """Store 0..1 RGB values as a 16-bit PNG, with colour chunks before the pixels."""
    data = imagecodecs.png_encode((np.asarray(values) * 65535 + 0.5).astype(np.uint16))
    # Signature and IHDR take 33 bytes. Drop whatever the encoder said about colour.
    body, rest = b"", data[33:]
    while rest:
        length = int.from_bytes(rest[:4], "big") + 12
        if rest[4:8] in (b"IDAT", b"IEND"):
            body += rest[:length]
        rest = rest[length:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data[:33] + b"".join(_chunk(*c) for c in chunks) + body)
    return path


def _pq(nits) -> np.ndarray:
    y = np.power(np.asarray(nits, dtype=np.float64) / 10_000, 0.1593017578125)
    return np.power((0.8359375 + 18.8515625 * y) / (1 + 18.6875 * y), 78.84375)


def _grey(values) -> np.ndarray:
    return np.repeat(np.asarray(values, dtype=np.float64)[None, :, None], 3, axis=2)


PQ_CHUNKS = {
    "cicp": [(b"cICP", bytes([9, 16, 0, 1]))],
    "icc tag": [(b"iCCP", _icc(b"any name", bytes([9, 16, 0, 1])))],
    "icc name": [(b"iCCP", _icc(b"RGB_D65_202_Rel_PeQ"))],
    "metadata": [(b"cHRM", BT2020_CHRM), (b"cLLI", CLLI)],
}


# ── What the numbers in a PNG mean ───────────────────────────────────────────


@pytest.mark.parametrize("chunks", PQ_CHUNKS.values(), ids=PQ_CHUNKS.keys())
def test_pq_pngs_are_recognised_however_they_say_it(tmp_path, chunks):
    nits = [0, 5, 80, 203, 1000, 4000]
    png = _write_png(tmp_path / "pq.png", _grey(_pq(nits)), *chunks)

    encoding = hdr_processor.read_png_encoding(png)
    assert (encoding.transfer, encoding.primaries) == ("pq", "bt2020")
    assert hdr_processor.is_hdr_source(png)
    light = hdr_processor._png_to_scrgb(hdr_processor.decode_hdr_png(png), encoding)
    np.testing.assert_allclose(light[0] * 80, np.array([nits] * 3).T, rtol=0.01, atol=0.05)


def test_bt2020_colours_are_converted_and_not_just_relabelled(tmp_path):
    # sRGB red at 100 nits, written in BT.2020 primaries.
    red = np.array([[[0.6274, 0.0691, 0.0164]]]) * 100
    png = _write_png(tmp_path / "red.png", _pq(red), *PQ_CHUNKS["cicp"])
    encoding = hdr_processor.read_png_encoding(png)
    light = hdr_processor._png_to_scrgb(hdr_processor.decode_hdr_png(png), encoding)
    np.testing.assert_allclose(light[0, 0] * 80, [100, 0, 0], atol=0.5)


def test_hlg_white_lands_at_203_nits(tmp_path):
    png = _write_png(tmp_path / "hlg.png", _grey([0.0, 0.75, 1.0]), (b"cICP", bytes([9, 18, 0, 1])))
    assert hdr_processor.is_hdr_source(png)
    light = hdr_processor._png_to_scrgb(
        hdr_processor.decode_hdr_png(png), hdr_processor.read_png_encoding(png)
    )
    np.testing.assert_allclose(light[0, :, 1] * 80, [0, 203, 1000], rtol=0.01, atol=0.1)


SDR_CHUNKS = {
    "no chunks": [],
    "sRGB": [(b"sRGB", b"\0"), (b"gAMA", struct.pack(">I", 45455))],
    "sRGB gamma only": [(b"gAMA", struct.pack(">I", 45455))],
    "sRGB code points": [(b"cICP", bytes([1, 13, 0, 1]))],
    "unknown profile": [(b"iCCP", _icc(b"My monitor"))],
    "broken profile": [(b"iCCP", b"RGB\0\0not zlib")],
}


@pytest.mark.parametrize("chunks", SDR_CHUNKS.values(), ids=SDR_CHUNKS.keys())
@pytest.mark.parametrize("algorithm", ["natural", "reinhard"])
def test_a_16_bit_sdr_png_keeps_its_colours(tmp_path, chunks, algorithm):
    """These used to be read as linear light and tone-mapped: white came out as 188."""
    wanted = np.arange(0, 256, 5)
    png = _write_png(tmp_path / "sdr.png", _grey(wanted / 255), *chunks)

    assert hdr_processor.is_hdr_png(png) and not hdr_processor.is_hdr_source(png)
    picture = np.asarray(hdr_processor.render_sdr_pil(png, algorithm=algorithm, exposure=2.0))
    assert np.abs(picture[0, :, 0].astype(int) - wanted).max() <= 1


def test_linear_and_gamma_pngs_follow_their_gama_chunk(tmp_path):
    linear = _write_png(tmp_path / "linear.png", _grey([0.2140]), (b"gAMA", struct.pack(">I", 100_000)))
    assert np.asarray(hdr_processor.render_sdr_pil(linear))[0, 0, 0] == pytest.approx(127, abs=1)
    steep = _write_png(tmp_path / "steep.png", _grey([0.5]), (b"gAMA", struct.pack(">I", 55_556)))
    assert np.asarray(hdr_processor.render_sdr_pil(steep))[0, 0, 0] == pytest.approx(146, abs=2)


def test_png_reader_survives_damaged_files(tmp_path):
    good = _write_png(tmp_path / "good.png", _grey([0.5]), (b"iCCP", _icc(b"x")))
    data = good.read_bytes()
    for cut in (0, 7, 8, 20, 33, 40, 50):
        bad = tmp_path / f"cut{cut}.png"
        bad.write_bytes(data[:cut])
        hdr_processor.read_png_encoding(bad)
        assert not hdr_processor.is_hdr_source(bad)
    # A profile that claims more tags than it has.
    lying = _write_png(tmp_path / "lying.png", _grey([0.5]),
                       (b"iCCP", b"x\0\0" + zlib.compress(b"\0" * 128 + b"\xff" * 40)))
    assert hdr_processor.read_png_encoding(lying).transfer == "srgb"
    assert hdr_processor.read_png_encoding(tmp_path / "missing.png") is None


def test_an_8_bit_jxr_is_read_as_srgb(tmp_path, monkeypatch):
    class Codecs:
        @staticmethod
        def jpegxr_decode(_):
            return np.full((2, 2, 3), 128, np.uint8)

    monkeypatch.setattr(hdr_processor, "_get_imagecodecs", lambda: Codecs)
    path = tmp_path / "sdr.jxr"
    path.write_bytes(hdr_processor.JXR_MAGIC + b"\0" * 16)
    assert hdr_processor.decode_jxr(path)[0, 0, 0] == pytest.approx(0.2159, abs=0.001)


# ── The natural tone map ─────────────────────────────────────────────────────


def _codes(nits: np.ndarray, **options) -> np.ndarray:
    return hdr_processor.to_8bit_srgb(
        hdr_processor.tone_map((nits / 80).astype(np.float32), **options)
    )


def _ramp(top: float, size: int = 1000) -> np.ndarray:
    return np.repeat(np.linspace(0, top, size)[None, :, None], 3, axis=2)


def test_natural_is_the_default_and_unknown_names_fall_back_to_it():
    light = np.random.default_rng(3).random((8, 8, 3), dtype=np.float32) * 6
    wanted = hdr_processor.tone_map(light, algorithm="natural")
    np.testing.assert_array_equal(hdr_processor.tone_map(light), wanted)
    np.testing.assert_array_equal(hdr_processor.tone_map(light, algorithm="no such"), wanted)


@pytest.mark.parametrize("top", [30, 150, 203, 400, 1000, 4000])
def test_natural_never_reverses_brightness(top):
    codes = _codes(_ramp(top))[0, :, 0].astype(int)
    assert (np.diff(codes) >= 0).all()
    assert codes[0] == 0


def test_natural_uses_the_whole_range_and_keeps_shadows_dark():
    codes = _codes(_ramp(1000))[0, :, 0]
    assert codes[-1] == 255
    # A mostly bright picture is what Reinhard washed out: 20 nits came out as 124.
    twenty_nits = _codes(np.concatenate([_ramp(1000), np.full((1, 50, 3), 20.0)], axis=1))[0, -1, 0]
    assert 50 <= twenty_nits <= 90
    # Detail in the highlights survives.
    assert codes[400] < codes[600] < codes[800] < codes[950]


def test_natural_keeps_a_dark_scene_dark_but_readable():
    codes = _codes(np.full((20, 20, 3), 4.0))
    assert 50 <= codes[0, 0, 0] <= 65


def test_natural_keeps_hue_better_than_bending_each_channel():
    light = np.zeros((10, 1000, 3), np.float32)
    light[:, :, 0], light[:, :, 1] = 900, 300  # bright orange
    red, green, blue = _codes(light)[0, 0].astype(int)
    assert red == 255 and blue == 0
    # Reinhard turns the same orange into yellow.
    assert green < _codes(light, algorithm="reinhard")[0, 0, 1] - 20


def test_natural_ignores_negative_and_broken_values():
    light = np.full((4, 4, 3), 1.0, np.float32)
    light[0, 0] = (-3.0, 0.5, np.nan)
    out = hdr_processor.tone_map(light)
    assert np.isfinite(out).all() and out.min() >= 0 and out.max() <= 1
    assert out[0, 0, 0] == 0 and out[0, 0, 2] == 0


def test_exposure_brightens_natural_without_clipping_highlights():
    dim, bright = _codes(_ramp(600)), _codes(_ramp(600), exposure=2.0)
    assert bright[0, 100, 0] > dim[0, 100, 0]
    assert bright[0, 700, 0] < bright[0, 990, 0]


# ── Redoing the library ──────────────────────────────────────────────────────


@pytest.fixture
async def library(monkeypatch, tmp_path: Path):
    from backend.config import settings
    from backend.database import close_db, get_db, init_db
    from backend.services.image_processor import invalidate_tone_map_cache

    await close_db()
    monkeypatch.setattr(settings, "db_path", tmp_path / "redo.db")
    monkeypatch.setattr(settings, "library_dir", tmp_path / "library")
    monkeypatch.setattr(settings, "thumbnail_dir", tmp_path / "cache")
    invalidate_tone_map_cache()
    await init_db()
    try:
        yield await get_db(), settings
    finally:
        await hdr_redo_service.shut_down()
        await close_db()
        invalidate_tone_map_cache()


async def _add(db, settings, name: str, *, hdr: bool = True) -> dict:
    from backend.services.image_processor import analyze_image
    from backend.services.screenshot_service import create_screenshot

    await db.execute("INSERT OR IGNORE INTO games (name, folder_name) VALUES ('Lumen', 'Lumen')")
    await db.commit()
    cursor = await db.execute("SELECT id FROM games WHERE name = 'Lumen'")
    game_id = (await cursor.fetchone())[0]
    path = settings.library_dir / "Lumen" / "screenshots" / name
    seed = sum(name.encode())
    if hdr:
        light = np.linspace(0, 900 + seed, 64 * 36).reshape(36, 64, 1).repeat(3, axis=2)
        _write_png(path, _pq(light), *PQ_CHUNKS["icc tag"])
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 36), (seed % 255, 80, 40)).save(path)
    info = analyze_image(path, "Lumen", path.stem)
    return await create_screenshot(
        game_id=game_id, filename=name, file_path=f"Lumen/screenshots/{name}",
        width=64, height=36, format="png", is_hdr=info["is_hdr"],
        thumbnail_path_sm=info["thumbnail_path_sm"], thumbnail_path_md=info["thumbnail_path_md"],
        preview_path=info["preview_path"], perceptual_hash=info["perceptual_hash"],
    )


async def _age(db) -> None:
    """Make every screenshot old, so a new version shows in ``updated_at``."""
    await db.execute("UPDATE screenshots SET uploaded_at = '2020-01-01 00:00:00', updated_at = '2020-01-01 00:00:00'")
    await db.commit()


async def _finish() -> dict:
    await asyncio.wait_for(hdr_redo_service._task, 30)
    return await hdr_redo_service.get_status()


def _thumbnail(settings, shot: dict) -> Path:
    return settings.thumbnail_dir / "Lumen" / "300" / Path(shot["thumbnail_path_sm"]).name


async def _updated(db, shot: dict) -> str:
    cursor = await db.execute("SELECT updated_at FROM screenshots WHERE id = ?", (shot["id"],))
    return (await cursor.fetchone())[0]


async def test_redo_converts_only_hdr_files_and_gives_them_new_addresses(library):
    from backend.routers.settings import PreferenceUpdate, save_preferences

    db, settings = library
    hdr = await _add(db, settings, "bright.png")
    sdr = await _add(db, settings, "plain.png", hdr=False)
    await _age(db)
    before = {shot["id"]: _thumbnail(settings, shot).read_bytes() for shot in (hdr, sdr)}
    assert (await hdr_redo_service.get_status())["state"] == "idle"

    await save_preferences(PreferenceUpdate(tone_map_algorithm="reinhard", tone_map_exposure=1.0))
    assert (await hdr_redo_service.get_status())["state"] == "idle"  # saving alone starts nothing
    started = await hdr_redo_service.start()
    assert (started["state"], started["files"], started["total"]) == ("running", 1, 1)
    done = await _finish()

    assert (done["state"], done["processed"], done["total"], done["errors"]) == ("done", 1, 1, 0)
    assert _thumbnail(settings, hdr).read_bytes() != before[hdr["id"]]
    assert _thumbnail(settings, sdr).read_bytes() == before[sdr["id"]]
    assert await _updated(db, hdr) > "2020-01-02"
    assert await _updated(db, sdr) == "2020-01-01 00:00:00"


async def test_redo_gives_older_captures_the_hdr_picture(library):
    from backend.routers.screenshots import get_full
    from backend.services.image_processor import analyze_image
    from backend.services.screenshot_service import create_screenshot

    db, settings = library
    cursor = await db.execute("INSERT INTO games (name, folder_name) VALUES ('Lumen', 'Lumen')")
    await db.commit()
    source = settings.library_dir / "Lumen/screenshots/lamp.jxr"
    source.parent.mkdir(parents=True)
    light = np.linspace(0, 12, 640 * 360, dtype=np.float16).reshape(360, 640, 1).repeat(4, axis=2)
    source.write_bytes(imagecodecs.jpegxr_encode(light))
    info = analyze_image(source, "Lumen", "lamp")
    shot = await create_screenshot(
        game_id=cursor.lastrowid, filename="lamp.jxr", file_path="Lumen/screenshots/lamp.jxr",
        width=640, height=360, format="jxr", is_hdr=info["is_hdr"],
        thumbnail_path_sm=info["thumbnail_path_sm"], thumbnail_path_md=info["thumbnail_path_md"],
        preview_path=info["preview_path"],
    )
    await _age(db)
    full = Path((await get_full(shot["id"])).path)
    Image.new("RGB", (640, 360)).save(full)  # what 1.8.0 and older left here has no HDR
    assert b"21496" not in full.read_bytes()

    await hdr_redo_service.start()
    assert (await _finish())["errors"] == 0
    assert Path((await get_full(shot["id"])).path) == full
    assert b"21496" in full.read_bytes()
    assert await _updated(db, shot) > "2020-01-02"


async def test_redo_corrects_16_bit_files_that_are_not_hdr(library):
    db, settings = library
    shot = await _add(db, settings, "deep.png", hdr=False)
    _write_png(settings.library_dir / "Lumen/screenshots/deep.png", np.full((36, 64, 3), 1.0))
    # Before 1.8.0 every 16-bit PNG was stored as HDR.
    await db.execute("UPDATE screenshots SET is_hdr = 1 WHERE id = ?", (shot["id"],))
    await db.commit()
    await hdr_redo_service.start()
    assert (await _finish())["state"] == "done"

    cursor = await db.execute(
        "SELECT is_hdr, thumbnail_path_sm FROM screenshots WHERE id = ?", (shot["id"],)
    )
    is_hdr, thumbnail = await cursor.fetchone()
    assert is_hdr == 0
    with Image.open(_thumbnail(settings, {"thumbnail_path_sm": thumbnail})) as picture:
        assert min(picture.getpixel((10, 10))) >= 254
    assert (await hdr_redo_service.get_status())["files"] == 0


async def test_redo_can_be_stopped_and_continued(library, monkeypatch):
    db, settings = library
    for index in range(5):
        await _add(db, settings, f"shot{index}.png")
    convert, seen = hdr_redo_service._convert, []

    async def stop_after_two(connection, screenshot_id, *rest):
        await convert(connection, screenshot_id, *rest)
        await connection.commit()
        seen.append(screenshot_id)
        if len(seen) == 2:
            await hdr_redo_service.stop()

    monkeypatch.setattr(hdr_redo_service, "_convert", stop_after_two)
    await hdr_redo_service.start()
    stopped = await _finish()
    assert (stopped["state"], stopped["processed"], stopped["total"]) == ("stopped", 2, 5)

    assert (await hdr_redo_service.start())["state"] == "running"
    done = await _finish()
    assert (done["state"], done["processed"]) == ("done", 5)
    assert len(seen) == len(set(seen)) == 5  # nothing was converted twice


async def test_redo_resumes_after_a_restart(library, monkeypatch):
    db, settings = library
    for index in range(3):
        await _add(db, settings, f"shot{index}.png")
    convert, hold, reached = hdr_redo_service._convert, asyncio.Event(), asyncio.Event()

    async def hang_on_second(connection, screenshot_id, *rest):
        if screenshot_id == 2 and not hold.is_set():
            reached.set()
            await hold.wait()
        await convert(connection, screenshot_id, *rest)

    monkeypatch.setattr(hdr_redo_service, "_convert", hang_on_second)
    await hdr_redo_service.start()
    await asyncio.wait_for(reached.wait(), 30)
    await hdr_redo_service.shut_down()
    assert (await hdr_redo_service.get_status())["processed"] == 1

    hold.set()
    await hdr_redo_service.resume()
    done = await _finish()
    assert (done["state"], done["processed"], done["errors"]) == ("done", 3, 0)


async def test_changing_the_look_during_a_redo_begins_again(library, monkeypatch):
    from backend.routers.settings import PreferenceUpdate, save_preferences

    db, settings = library
    shots = [await _add(db, settings, f"shot{index}.png") for index in range(3)]
    convert, seen = hdr_redo_service._convert, []

    async def change_midway(connection, screenshot_id, *rest):
        seen.append(screenshot_id)
        await convert(connection, screenshot_id, *rest)
        await connection.commit()
        if len(seen) == 2:
            # The form sends every field; the folder alone must not restart anything.
            await save_preferences(PreferenceUpdate(
                specialk_path="/games", tone_map_algorithm="natural", tone_map_exposure=1.0))
            assert (await hdr_redo_service.get_status())["processed"] == 1
            await save_preferences(PreferenceUpdate(tone_map_algorithm="clip"))

    monkeypatch.setattr(hdr_redo_service, "_convert", change_midway)
    await hdr_redo_service.start()
    done = await _finish()
    assert (done["state"], done["processed"], done["total"]) == ("done", 3, 3)
    assert seen == [1, 2, 1, 2, 3]

    after = [_thumbnail(settings, shot).read_bytes() for shot in shots]
    await hdr_redo_service.start()
    await _finish()
    assert after == [_thumbnail(settings, shot).read_bytes() for shot in shots]


async def test_redo_carries_on_past_a_missing_original(library):
    db, settings = library
    gone = await _add(db, settings, "gone.png")
    kept = await _add(db, settings, "kept.png")
    await _age(db)
    (settings.library_dir / gone["file_path"]).unlink()
    await hdr_redo_service.start()
    done = await _finish()
    assert (done["state"], done["processed"], done["errors"]) == ("done", 2, 1)
    assert _thumbnail(settings, gone).exists()
    assert await _updated(db, kept) > "2020-01-02"


async def test_a_failed_redo_continues_where_it_was(library, monkeypatch):
    db, settings = library
    for index in range(3):
        await _add(db, settings, f"shot{index}.png")
    convert, broken = hdr_redo_service._convert, True

    async def fail_on_second(connection, screenshot_id, *rest):
        if broken and screenshot_id == 2:
            raise RuntimeError("database is locked")
        await convert(connection, screenshot_id, *rest)

    monkeypatch.setattr(hdr_redo_service, "_convert", fail_on_second)
    await hdr_redo_service.start()
    failed = await _finish()
    assert (failed["state"], failed["processed"]) == ("failed", 1)
    broken = False
    await hdr_redo_service.start()
    done = await _finish()
    assert (done["state"], done["processed"], done["total"]) == ("done", 3, 3)


# ── The new default on existing servers ──────────────────────────────────────


@pytest.mark.parametrize("stored, kept", [
    ({"tone_map_algorithm": "reinhard", "tone_map_exposure": "1.000"}, False),
    ({"tone_map_algorithm": "reinhard"}, False),
    ({"tone_map_algorithm": "reinhard", "tone_map_exposure": "1.500"}, True),
    ({"tone_map_algorithm": "aces", "tone_map_exposure": "1.000"}, True),
])
async def test_m025_drops_only_the_old_default(library, stored, kept):
    from backend.migrations import m025_natural_tone_map

    db, _ = library
    await db.execute("INSERT INTO app_settings (key, value) VALUES ('specialk_path', '/games')")
    await db.executemany("INSERT INTO app_settings (key, value) VALUES (?, ?)", stored.items())
    await m025_natural_tone_map.upgrade(db)
    cursor = await db.execute("SELECT key, value FROM app_settings")
    assert dict(await cursor.fetchall()) == {"specialk_path": "/games"} | (stored if kept else {})
