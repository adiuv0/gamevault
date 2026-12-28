"""Updates: atomic migrations, the automatic backup, and page caching."""

import sqlite3
from contextlib import closing
from pathlib import Path

import aiosqlite
import httpx
import pytest
from fastapi import FastAPI

from backend.config import settings
from backend.migrations import runner

MIGRATIONS_DIR = Path(runner.__file__).parent


class StopsAfter:
    """A connection whose process dies after ``count`` more statements."""

    def __init__(self, db, count):
        self._db = db
        self._left = count

    def __getattr__(self, name):
        return getattr(self._db, name)

    async def execute(self, *args):
        if self._left == 0:
            raise KeyboardInterrupt
        self._left -= 1
        return await self._db.execute(*args)


def _schema(path) -> list:
    with closing(sqlite3.connect(path)) as db:
        return sorted(db.execute(
            "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
        ).fetchall())


async def _library_at(path, count: int) -> None:
    """A library whose first ``count`` migrations have run."""
    db = await aiosqlite.connect(path)
    everything = runner.MIGRATIONS
    try:
        runner.MIGRATIONS = everything[:count]
        await runner.run_migrations(db)
        await db.execute("INSERT INTO games (name, folder_name) VALUES ('Kept', 'Kept')")
        await db.commit()
    finally:
        runner.MIGRATIONS = everything
        await db.close()


def test_no_migration_commits_by_itself():
    for source in MIGRATIONS_DIR.glob("m0*.py"):
        text = source.read_text(encoding="utf-8")
        assert ".commit(" not in text and "executescript" not in text, source.name


async def test_interrupted_migration_leaves_nothing_behind_and_runs_again(tmp_path):
    complete = tmp_path / "complete.db"
    db = await aiosqlite.connect(complete)
    await runner.run_migrations(db)
    await db.close()

    for count, name in enumerate(runner.MIGRATIONS):
        # Stop after each statement of each migration, then start again.
        for statements in range(1, 60):
            path = tmp_path / f"{count}-{statements}.db"
            if count:
                await _library_at(path, count)
            else:
                db = await aiosqlite.connect(path)
                await db.close()

            module = runner.importlib.import_module(name)
            original = module.upgrade
            stopped = False

            async def dying(db, original=original, statements=statements):
                await original(StopsAfter(db, statements))

            module.upgrade = dying
            db = await aiosqlite.connect(path)
            try:
                before = _schema(path) if count else None
                everything = runner.MIGRATIONS
                runner.MIGRATIONS = everything[: count + 1]
                try:
                    await runner.run_migrations(db)
                except KeyboardInterrupt:
                    stopped = True
                finally:
                    runner.MIGRATIONS = everything
                    module.upgrade = original
                if stopped and before is not None:
                    assert _schema(path) == before, f"{name} left changes behind"
                await runner.run_migrations(db)
            finally:
                await db.close()
            assert _schema(path) == _schema(complete), f"{name} after {statements} statements"
            path.unlink()
            if not stopped:
                break  # the migration has fewer statements than this
        else:
            pytest.fail(f"{name} has more statements than this test covers")


@pytest.fixture
async def data_dir(tmp_path, monkeypatch):
    from backend.database import close_db

    await close_db()
    for field, path in {
        "data_dir": tmp_path,
        "db_path": tmp_path / "gamevault.db",
        "library_dir": tmp_path / "library",
        "thumbnail_dir": tmp_path / "cache",
    }.items():
        monkeypatch.setattr(settings, field, path)
    yield tmp_path
    await close_db()


async def test_upgrade_backs_up_the_old_database_first(data_dir):
    from backend.database import init_db
    from backend.services.backup_service import verify_state_backup

    await _library_at(data_dir / "gamevault.db", len(runner.MIGRATIONS) - 1)
    with closing(sqlite3.connect(data_dir / "gamevault.db")) as db:
        # An unfinished upload stops a manual backup; it must not stop this one.
        db.execute("INSERT INTO upload_jobs (task_id, game_id, total_files) VALUES ('t', 1, 1)")
        db.commit()

    await init_db()

    [bundle] = (data_dir / "backups").iterdir()
    assert bundle.name.startswith("gamevault-state-before-")
    verified = verify_state_backup(bundle)
    assert list(verified.applied_migrations) == runner.MIGRATIONS[:-1]
    with closing(sqlite3.connect(bundle / "gamevault.db")) as db:
        assert db.execute("SELECT name FROM games").fetchall() == [("Kept",)]
        assert db.execute("SELECT status FROM upload_jobs").fetchall() == [("failed",)]
    with closing(sqlite3.connect(data_dir / "gamevault.db")) as db:
        assert db.execute("SELECT status FROM upload_jobs").fetchall() == [("pending",)]


async def test_no_backup_for_a_new_library_or_an_unchanged_schema(data_dir):
    from backend.database import init_db

    await init_db()
    await init_db()
    assert not (data_dir / "backups").exists()


async def test_a_failed_backup_does_not_stop_the_upgrade(data_dir, caplog):
    from backend.database import get_db, init_db

    await _library_at(data_dir / "gamevault.db", len(runner.MIGRATIONS) - 1)
    (data_dir / "backups").write_text("a file where the folder should go")

    await init_db()

    assert "Could not back up the database" in caplog.text
    cursor = await (await get_db()).execute("SELECT COUNT(*) FROM _migrations")
    assert (await cursor.fetchone())[0] == len(runner.MIGRATIONS)


async def test_only_old_automatic_backups_are_pruned(data_dir):
    import os

    from backend.services.backup_service import create_pre_upgrade_backup

    await _library_at(data_dir / "gamevault.db", len(runner.MIGRATIONS))
    root = data_dir / "backups"
    names = [f"gamevault-state-before-1.0.{n}-20260101T00000{n}Z" for n in range(4)]
    for age, name in enumerate(reversed(names), start=1):
        (root / name).mkdir(parents=True)
        os.utime(root / name, (1_700_000_000 - age, 1_700_000_000 - age))
    (root / "gamevault-state-20250101T000000Z").mkdir()

    newest = create_pre_upgrade_backup()

    assert {path.name for path in root.iterdir()} == {
        newest.name, names[3], names[2], "gamevault-state-20250101T000000Z",
    }


async def test_browsers_recheck_the_page_and_keep_the_assets(tmp_path):
    from backend.main import mount_frontend

    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("page")
    (dist / "favicon.svg").write_text("<svg/>")
    (dist / "assets" / "index-abc123.js").write_text("code")
    app = FastAPI()
    mount_frontend(app, dist)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for path in ("/", "/games/1", "/favicon.svg"):
            assert (await client.get(path)).headers["cache-control"] == "no-cache"
        asset = await client.get("/assets/index-abc123.js")
        assert asset.headers["cache-control"] == "public, max-age=31536000, immutable"
        again = await client.get(
            "/assets/index-abc123.js", headers={"If-None-Match": asset.headers["etag"]}
        )
        assert again.status_code == 304
