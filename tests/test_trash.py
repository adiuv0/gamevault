"""The trash: undo a delete, add a deleted game again, and empty it after 30 days."""

import importlib
from pathlib import Path

import aiosqlite
import httpx
import pytest
from PIL import Image

from backend.migrations.runner import MIGRATIONS, run_migrations
from tests.test_steam_capture_times import APP_ID, FakeSteam, _run_import


@pytest.fixture
async def library(monkeypatch, tmp_path: Path):
    from backend.config import settings
    from backend.database import close_db, init_db

    await close_db()
    for field, path in {"data_dir": tmp_path, "db_path": tmp_path / "state.db",
                        "library_dir": tmp_path / "library", "thumbnail_dir": tmp_path / "cache"}.items():
        monkeypatch.setattr(settings, field, path)
    await init_db()
    yield settings
    await close_db()


def _client() -> httpx.AsyncClient:
    from backend.main import app

    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _query(sql: str, params=()) -> list[tuple]:
    from backend.database import get_db

    db = await get_db()
    return [tuple(row) for row in await (await db.execute(sql, params)).fetchall()]


async def _run(sql: str, params=()) -> None:
    from backend.database import get_db

    db = await get_db()
    await db.execute(sql, params)
    await db.commit()


async def _shot(settings, game: dict, name: str, shade: int, **fields) -> dict:
    """A real image in the library, with thumbnails, a preview and its true hash."""
    from backend.services.image_processor import compute_sha256, generate_thumbnails_with_hash
    from backend.services.screenshot_service import create_screenshot

    folder = game["folder_name"]
    path = settings.library_dir / folder / "screenshots" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 36), (shade, 40, 90)).save(path)
    sm, md, preview, _ = generate_thumbnails_with_hash(path, folder, Path(name).stem)
    return await create_screenshot(
        game["id"], name, f"{folder}/screenshots/{name}",
        thumbnail_path_sm=sm, thumbnail_path_md=md, preview_path=preview,
        sha256_hash=compute_sha256(path), file_size=path.stat().st_size,
        format=path.suffix.lstrip("."), **fields,
    )


async def _game(settings, name: str = "Portal 2", app_id: int | None = APP_ID) -> tuple[dict, list[dict]]:
    """A game with two captures: a JPG/PNG pair with everything attached, and a single."""
    from backend.services import game_service
    from backend.services import screenshot_service as shots

    game = await game_service.create_game(name, steam_app_id=app_id)
    pair = await _shot(settings, game, "a.jpg", 10, taken_at="2024-05-01T20:00:00")
    variant = await _shot(settings, game, "a.png", 11, capture_group_id=pair["id"])
    single = await _shot(settings, game, "b.jpg", 90, taken_at="2024-05-02T21:00:00",
                         steam_screenshot_id="7001")
    await shots.save_annotation(pair["id"], "first portal")
    await shots.toggle_favorite(single["id"])
    await _run("INSERT INTO share_links (screenshot_id, token, view_count) VALUES (?, 'tok', 4)",
               (single["id"],))
    return game, [pair, variant, single]


async def _snapshot() -> dict:
    """Everything a restore has to put back, except when a game was last changed."""
    columns = [name for (name,) in await _query("SELECT name FROM pragma_table_info('games')")
               if name != "updated_at"]
    return {
        "games": await _query(f"SELECT {', '.join(columns)} FROM games ORDER BY id"),
        "screenshots": await _query("SELECT * FROM screenshots ORDER BY id"),
        "annotations": await _query("SELECT * FROM annotations ORDER BY id"),
        "share_links": await _query("SELECT * FROM share_links ORDER BY id"),
        "search": await _query("SELECT rowid, * FROM screenshots_fts_content ORDER BY rowid"),
        "redirects": await _query("SELECT * FROM game_redirects ORDER BY source_id"),
        "duplicates": await _query(
            "SELECT game_id, left_screenshot_id, right_screenshot_id, status FROM duplicate_candidates"
        ),
        "deleted": await _query(
            "SELECT sha256_hash, filename, game_id, steam_screenshot_id FROM deleted_screenshots"
        ),
    }


def _files(settings) -> set[str]:
    return {
        str(path.relative_to(root)) for root in (settings.library_dir, settings.thumbnail_dir)
        for path in root.rglob("*") if path.is_file()
    }


# ── Undo ─────────────────────────────────────────────────────────────────────


async def test_a_deleted_game_comes_back_exactly_as_it_was(library):
    from backend.services import game_service

    game, (pair, _, single) = await _game(library)
    # An old merge, a "not a duplicate" decision and a screenshot deleted earlier.
    source = await game_service.create_game("Portal Two")
    await game_service.merge_games(source["id"], game["id"])
    await _run(
        """INSERT INTO duplicate_candidates (game_id, left_screenshot_id, right_screenshot_id,
               hash_distance, reason, confidence, status)
           VALUES (?, ?, ?, 3, 'perceptual', 'possible', 'dismissed')""",
        (game["id"], pair["id"], single["id"]),
    )
    await _run("INSERT INTO deleted_screenshots (sha256_hash, filename, game_id) VALUES ('old', 'o.jpg', ?)",
               (source["id"],))
    before, files = await _snapshot(), _files(library)
    before["deleted"] = [("old", "o.jpg", game["id"], None)]

    async with _client() as client:
        deleted = (await client.delete(f"/api/games/{game['id']}")).json()
        assert (deleted["game_name"], deleted["deleted_captures"], deleted["deleted_files"]) == ("Portal 2", 2, 3)
        assert (await client.get(f"/api/games/{game['id']}")).status_code == 404
        assert _files(library) == files
        for table in ("screenshots", "screenshots_fts_content", "share_links", "deleted_screenshots"):
            assert await _query(f"SELECT 1 FROM {table}") == []

        listed = (await client.get("/api/trash")).json()
        assert listed["keep_days"] == 30
        item = listed["items"][0]
        assert (item["kind"], item["game_name"], item["capture_count"], item["file_count"]) == ("game", "Portal 2", 2, 3)
        assert len(item["previews"]) == 2
        # Marked as UTC, or the browser would read them as local time.
        assert item["deleted_at"].endswith("Z") and item["expires_at"] > item["deleted_at"]
        thumb = await client.get(f"/api/trash/files/{item['previews'][0]}/thumb")
        assert thumb.status_code == 200 and thumb.headers["content-type"] == "image/jpeg"

        restored = (await client.post(f"/api/trash/{deleted['trash_ids'][0]}/restore")).json()
        assert (restored["game_id"], restored["restored_captures"], restored["restored_files"]) == (game["id"], 2, 3)
        assert (await client.get("/api/trash")).json()["items"] == []
        # The second click finds nothing left to do.
        assert (await client.post(f"/api/trash/{deleted['trash_ids'][0]}/restore")).status_code == 404

    assert await _snapshot() == before
    assert _files(library) == files


async def test_undoing_a_bulk_delete_restores_the_captures_and_lets_sync_see_them(library):
    from backend.services.screenshot_service import is_deleted_hash

    game, (pair, _, single) = await _game(library)
    before = await _snapshot()
    async with _client() as client:
        deleted = (await client.post("/api/screenshots/delete", json={"ids": [pair["id"], single["id"]]})).json()
        assert (await client.get(f"/api/games/{game['id']}")).json()["screenshot_count"] == 0
        assert await is_deleted_hash(single["sha256_hash"])
        restored = (await client.post(f"/api/trash/{deleted['trash_ids'][0]}/restore")).json()
    assert restored["restored_captures"] == 2
    assert await _snapshot() == before


async def test_undoing_a_single_file_puts_it_back_into_its_capture(library):
    from backend.services import screenshot_service as shots

    _, (pair, variant, _) = await _game(library)
    async with _client() as client:
        deleted = (await client.delete(f"/api/screenshots/{pair['id']}?variant=true")).json()
        assert deleted["remaining_id"] == variant["id"]
        assert (await client.get("/api/trash")).json()["items"][0]["kind"] == "file"
        await client.post(f"/api/trash/{deleted['trash_ids'][0]}/restore")
    capture = await shots.get_capture_details(pair["id"])
    assert capture["variant_count"] == 2 and capture["has_annotation"]
    assert await _query("SELECT COUNT(*) FROM logical_captures") == [(2,)]


async def test_some_captures_can_be_restored_from_a_deleted_game(library):
    from backend.services.screenshot_service import is_deleted_hash

    game, (pair, variant, single) = await _game(library)
    async with _client() as client:
        trash_id = (await client.delete(f"/api/games/{game['id']}")).json()["trash_ids"][0]
        captures = (await client.get(f"/api/trash/{trash_id}/captures")).json()["captures"]
        assert [entry["capture_key"] for entry in captures] == [single["id"], pair["id"]]
        assert [entry["file_count"] for entry in captures] == [1, 2]
        restored = (await client.post(f"/api/trash/{trash_id}/restore", json={"captures": [single["id"]]})).json()
        assert restored["restored_captures"] == 1
        # The rest are now screenshots deleted from a game that exists.
        item = (await client.get("/api/trash")).json()["items"][0]
        assert (item["id"], item["kind"], item["file_count"]) == (trash_id, "captures", 2)
        assert await is_deleted_hash(variant["sha256_hash"])
        assert not await is_deleted_hash(single["sha256_hash"])
        await client.post(f"/api/trash/{trash_id}/restore")
    assert await _query("SELECT screenshot_count FROM games") == [(2,)]


# ── Adding a deleted game again ──────────────────────────────────────────────


async def test_creating_a_deleted_game_again_brings_it_back(library):
    game, _ = await _game(library)
    before = await _snapshot()
    async with _client() as client:
        await client.delete(f"/api/games/{game['id']}")
        response = await client.post("/api/games", json={"name": "portal 2"})
        assert response.status_code == 201
        assert (response.json()["id"], response.json()["restored_captures"]) == (game["id"], 2)
        assert (await client.get("/api/trash")).json()["items"] == []
        # A game that was never deleted is simply new.
        assert (await client.post("/api/games", json={"name": "Hades"})).json()["restored_captures"] == 0
        await client.delete("/api/games/%d" % (await _query("SELECT id FROM games WHERE name = 'Hades'"))[0])
    assert await _snapshot() == before


async def test_a_steam_import_brings_a_deleted_game_back_and_adds_only_what_is_new(library, monkeypatch):
    await _run_import(monkeypatch, FakeSteam())
    before = await _query("SELECT id, steam_screenshot_id FROM screenshots ORDER BY id")
    game_id = (await _query("SELECT id FROM games"))[0][0]
    async with _client() as client:
        await client.delete(f"/api/games/{game_id}")

    steam = FakeSteam()
    done = await _run_import(monkeypatch, steam)

    assert (done["skipped"], done["failed"]) == (3, 0)
    assert steam.downloads == []
    assert await _query("SELECT id, steam_screenshot_id FROM screenshots ORDER BY id") == before


async def test_a_steam_import_after_the_trash_is_empty_downloads_the_game_again(library, monkeypatch):
    await _run_import(monkeypatch, FakeSteam())
    game_id, one = (await _query("SELECT game_id, id FROM screenshots LIMIT 1"))[0]
    async with _client() as client:
        await client.delete(f"/api/screenshots/{one}")
        await client.delete(f"/api/games/{game_id}")
        await client.delete("/api/trash")

    await _run_import(monkeypatch, FakeSteam())
    assert await _query("SELECT COUNT(*) FROM screenshots") == [(3,)]


async def test_a_game_emptied_shot_by_shot_can_still_be_imported_again(library, monkeypatch):
    await _run_import(monkeypatch, FakeSteam())
    ids = [row[0] for row in await _query("SELECT id FROM screenshots")]
    game_id = (await _query("SELECT id FROM games"))[0][0]
    async with _client() as client:
        await client.post("/api/screenshots/delete", json={"ids": ids})
        await client.delete(f"/api/games/{game_id}")

    # Nothing of the game is left to protect: an import must not end up empty.
    await _run_import(monkeypatch, FakeSteam())
    assert await _query("SELECT COUNT(*) FROM screenshots") == [(3,)]


async def test_a_screenshot_deleted_before_its_game_stays_deleted_when_the_game_returns(library, monkeypatch):
    await _run_import(monkeypatch, FakeSteam())
    game_id, one = (await _query("SELECT game_id, id FROM screenshots LIMIT 1"))[0]
    async with _client() as client:
        await client.delete(f"/api/screenshots/{one}")
        await client.delete(f"/api/games/{game_id}")
    steam = FakeSteam()
    await _run_import(monkeypatch, steam)
    assert steam.downloads == []
    assert await _query("SELECT COUNT(*) FROM screenshots") == [(2,)]


async def test_a_special_k_import_brings_a_deleted_game_back(library, monkeypatch):
    from backend.services import game_service
    from backend.services import specialk_import_service as service

    game, _ = await _game(library)
    await game_service.delete_game(game["id"])
    source = library.data_dir / "SK" / "new.png"
    source.parent.mkdir()
    Image.new("RGB", (64, 36), (200, 200, 90)).save(source)
    scanned = service.ScannedGame("Portal 2", "Portal 2", [source], has_hdr=False, has_sdr=True)

    async def no_metadata(*args, **kwargs):
        return {}

    monkeypatch.setattr(service, "fetch_and_apply_metadata", no_metadata, raising=False)
    completed, _, failed = await service._import_game(1, scanned, 0, 1)

    assert (completed, failed) == (1, 0)
    assert await _query("SELECT id, screenshot_count FROM games") == [(game["id"], 3)]


async def _upload(settings, game_id: int, original: Path) -> list[dict]:
    from backend.services.upload_service import process_upload

    staged = settings.data_dir / "staging" / original.name
    staged.parent.mkdir(exist_ok=True)
    staged.write_bytes(original.read_bytes())
    return await process_upload("t-again", game_id, [(0, original.name, staged)])


async def test_uploading_a_deleted_file_again_uses_the_copy_in_the_trash(library):
    from backend.services import screenshot_service as shots

    game, (pair, variant, single) = await _game(library)
    originals = {shot["id"]: library.library_dir / shot["file_path"] for shot in (pair, variant, single)}
    files = _files(library)
    async with _client() as client:
        await client.delete(f"/api/screenshots/{pair['id']}")
        await client.delete(f"/api/screenshots/{single['id']}")

    results = await _upload(library, game["id"], originals[pair["id"]])

    assert [result["id"] for result in results] == [pair["id"]]
    assert (await shots.get_annotation(pair["id"]))["content"] == "first portal"
    assert await _query("SELECT id FROM screenshots ORDER BY id") == [(pair["id"],), (variant["id"],)]
    assert _files(library) == files


async def test_sync_starts_a_fresh_game_and_the_old_captures_still_come_back(library):
    """A new capture of a deleted game arrives from Sync, which isn't someone adding it."""
    from backend.services import game_service

    game, (pair, _, single) = await _game(library, app_id=None)
    await game_service.save_cover_image(game["id"], (library.library_dir / pair["file_path"]).read_bytes())
    original = library.library_dir / single["file_path"]
    async with _client() as client:
        trash_id = (await client.delete(f"/api/games/{game['id']}")).json()["trash_ids"][0]
        fresh = (await client.post("/api/games/by-name", json={"name": "Portal 2"})).json()
        assert fresh["id"] != game["id"] and fresh["folder_name"] != game["folder_name"]
        new = await _shot(library, fresh, "new.jpg", 230)
        assert await _query("SELECT COUNT(*) FROM screenshots") == [(1,)]

        # "Check every file again" in Sync offers the old files again: they aren't known...
        checked = (await client.post("/api/screenshots/check-hashes",
                                     json={"hashes": [single["sha256_hash"]]})).json()
        assert checked["new"] == [single["sha256_hash"]]
        # ...and the first one that arrives brings the whole game back.
        await _upload(library, fresh["id"], original)
        assert (await client.post(f"/api/trash/{trash_id}/restore")).status_code == 404
        # Old links to the game keep working.
        assert await _query("SELECT * FROM game_redirects") == [(game["id"], fresh["id"])]
        assert (await client.get(f"/api/games/{fresh['id']}/cover")).status_code == 200
    assert await _query("SELECT id, game_id FROM screenshots ORDER BY id") == sorted(
        [(shot["id"], fresh["id"]) for shot in (pair, single, new)] + [(pair["id"] + 1, fresh["id"])]
    )
    assert await _query("SELECT name, screenshot_count FROM games") == [("Portal 2", 3)]


async def test_restoring_over_a_file_that_was_added_again_keeps_one_copy_and_its_note(library):
    from backend.services import game_service
    from backend.services import screenshot_service as shots

    game, (pair, variant, single) = await _game(library, app_id=None)
    async with _client() as client:
        trash_id = (await client.delete(f"/api/games/{game['id']}")).json()["trash_ids"][0]
        other = await game_service.create_game("Portal 2 (again)")
        copy = await _shot(library, other, "copy.jpg", 10)
        assert copy["sha256_hash"] == pair["sha256_hash"]
        restored = (await client.post(f"/api/trash/{trash_id}/restore")).json()
    assert (restored["already_there"], restored["restored_files"], restored["restored_captures"]) == (1, 2, 2)
    assert (await shots.get_annotation(copy["id"]))["content"] == "first portal"
    assert await _query("SELECT id, capture_group_id FROM screenshots WHERE game_id = ? ORDER BY id",
                        (game["id"],)) == [(variant["id"], variant["id"]), (single["id"], single["id"])]
    assert not (library.library_dir / pair["file_path"]).exists()
    assert (library.library_dir / copy["file_path"]).exists()


# ── Originals that aren't there ──────────────────────────────────────────────


async def test_missing_originals_stay_in_the_trash_and_do_not_block_the_game(library):
    game, (pair, variant, single) = await _game(library)
    away = library.library_dir.with_name("unmounted")
    async with _client() as client:
        trash_id = (await client.delete(f"/api/games/{game['id']}")).json()["trash_ids"][0]
        library.library_dir.rename(away)
        response = await client.post(f"/api/trash/{trash_id}/restore")
        assert response.status_code == 409 and "library folder" in response.json()["detail"]
        assert await _query("SELECT 1 FROM games") == []
        library.library_dir.mkdir()
        created = (await client.post("/api/games", json={"name": "Portal 2"})).json()
        assert (created["restored_captures"], created["id"] != game["id"]) == (0, True)

        # One original turns up again: that one comes back, the others wait.
        target = library.library_dir / single["file_path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((away / single["file_path"]).read_bytes())
        restored = (await client.post(f"/api/trash/{trash_id}/restore")).json()
        assert (restored["restored_files"], restored["missing_files"]) == (1, 2)
        assert (await client.get("/api/trash")).json()["items"][0]["file_count"] == 2
    # A missing file must stay importable.
    assert await _query("SELECT 1 FROM deleted_screenshots") == []


# ── Emptying ─────────────────────────────────────────────────────────────────


async def test_only_old_deletes_are_removed_and_nothing_still_in_use(library):
    from backend.services import game_service, trash_service
    from backend.services import screenshot_service as shots

    game, (pair, _, single) = await _game(library)
    kept_game = await game_service.create_game("Kept")
    kept = await _shot(library, kept_game, "k.jpg", 150)
    # Another row uses the same original as the deleted single (an old double import).
    twin = await shots.create_screenshot(kept_game["id"], "twin.jpg", single["file_path"],
                                         thumbnail_path_sm=single["thumbnail_path_sm"])
    async with _client() as client:
        await client.delete(f"/api/games/{game['id']}")
        recent = (await client.delete(f"/api/screenshots/{kept['id']}")).json()["trash_ids"][0]

    assert await trash_service.delete_expired() == 0
    await _run("UPDATE trash_items SET deleted_at = datetime('now', '-31 days') WHERE id != ?", (recent,))
    assert await trash_service.delete_expired() == 1

    left = _files(library)
    assert single["file_path"] in left and pair["file_path"] not in left
    assert kept["file_path"] in left
    assert await _query("SELECT id FROM trash_items") == [(recent,)]
    assert await _query("SELECT id FROM screenshots") == [(twin["id"],)]


async def test_removing_a_game_for_good_leaves_files_gamevault_does_not_know(library):
    game, _ = await _game(library)
    folder = library.library_dir / game["folder_name"]
    (folder / "my notes.txt").write_text("mine")
    async with _client() as client:
        trash_id = (await client.delete(f"/api/games/{game['id']}")).json()["trash_ids"][0]
        gone = (await client.delete(f"/api/trash/{trash_id}")).json()
        assert gone["deleted"] == 1 and gone["removed_from_disk"] == 12
        assert (await client.delete(f"/api/trash/{trash_id}")).status_code == 404
    assert [path.name for path in folder.rglob("*")] == ["my notes.txt"]
    assert not (library.thumbnail_dir / game["folder_name"]).exists()


async def test_cleaning_up_empty_games_skips_one_that_is_still_receiving_files(library):
    from backend.services import game_service

    empty = await game_service.create_game("Empty")
    busy = await game_service.create_game("Busy")
    await _shot(library, busy, "x.jpg", 5, recalculate_stats=False)
    assert (await game_service.get_game(busy["id"]))["screenshot_count"] == 0
    async with _client() as client:
        result = (await client.post("/api/games/cleanup-empty")).json()
        assert result == {"deleted_count": 1, "deleted_games": ["Empty"]}
        assert (await client.get("/api/trash")).json()["items"] == []
    assert not (library.library_dir / empty["folder_name"]).exists()
    assert (library.library_dir / busy["folder_name"] / "screenshots" / "x.jpg").exists()


async def test_the_trash_needs_a_sign_in_when_a_password_is_set(library, monkeypatch):
    from backend import auth

    monkeypatch.setattr(library, "disable_auth", False)
    await auth.set_password("correct horse")
    async with _client() as client:
        for method, url in (("GET", "/api/trash"), ("DELETE", "/api/trash"), ("GET", "/api/trash/1/captures"),
                            ("POST", "/api/trash/1/restore"), ("DELETE", "/api/trash/1"),
                            ("GET", "/api/trash/files/1/thumb")):
            assert (await client.request(method, url)).status_code == 401, url


# ── Steam ids of deleted screenshots ─────────────────────────────────────────


async def test_an_import_downloads_a_screenshot_deleted_before_this_release_only_once(library, monkeypatch):
    await _run_import(monkeypatch, FakeSteam())
    one = (await _query("SELECT id FROM screenshots WHERE steam_screenshot_id = '9002'"))[0][0]
    async with _client() as client:
        await client.delete(f"/api/screenshots/{one}")
    await _run("UPDATE deleted_screenshots SET steam_screenshot_id = NULL")

    for expected in (1, 0):
        steam = FakeSteam()
        await _run_import(monkeypatch, steam)
        assert len(steam.downloads) == expected
    assert await _query("SELECT COUNT(*) FROM screenshots") == [(2,)]


async def test_the_migration_keeps_existing_deletion_records(tmp_path):
    async with aiosqlite.connect(tmp_path / "old.db") as db:
        await db.execute(
            """CREATE TABLE _migrations (id INTEGER PRIMARY KEY AUTOINCREMENT,
                   name TEXT NOT NULL UNIQUE, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"""
        )
        for name in MIGRATIONS[:23]:
            await importlib.import_module(name).upgrade(db)
            await db.execute("INSERT INTO _migrations (name) VALUES (?)", (name,))
        await db.execute("INSERT INTO deleted_screenshots (sha256_hash, filename) VALUES ('s', 'f.jpg')")
        await db.commit()
        await run_migrations(db)
        cursor = await db.execute("SELECT sha256_hash, filename, steam_screenshot_id FROM deleted_screenshots")
        assert [tuple(row) for row in await cursor.fetchall()] == [("s", "f.jpg", None)]
        cursor = await db.execute("SELECT COUNT(*) FROM trash_items")
        assert (await cursor.fetchone())[0] == 0
