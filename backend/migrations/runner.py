"""Database migration runner.

Uses a simple version tracking table to run migrations in order.
Each migration is a Python module with an `upgrade(db)` async function.
"""

import importlib

import aiosqlite

# List of migration modules in order
MIGRATIONS = [
    "backend.migrations.m001_initial",
    "backend.migrations.m002_gallery",
    "backend.migrations.m003_specialk",
    "backend.migrations.m004_resanitize_annotations",
    "backend.migrations.m005_drop_tags",
    "backend.migrations.m006_gallery_indexes",
    "backend.migrations.m007_capture_groups",
    "backend.migrations.m008_duplicate_review",
    "backend.migrations.m009_preview_cache",
    "backend.migrations.m010_durable_import_jobs",
    "backend.migrations.m011_durable_upload_jobs",
    "backend.migrations.m012_hdr_classification",
    "backend.migrations.m013_merge_redirects",
    "backend.migrations.m014_logical_capture_views",
    "backend.migrations.m015_capture_primary",
    "backend.migrations.m016_device_tokens",
    "backend.migrations.m017_repair_capture_variants",
    "backend.migrations.m018_steam_capture_times",
    "backend.migrations.m019_game_accent_color",
    "backend.migrations.m020_pair_untimed_variants",
    "backend.migrations.m021_library_revision",
    "backend.migrations.m022_embedded_capture_times",
    "backend.migrations.m023_deleted_screenshots",
    "backend.migrations.m024_trash",
    "backend.migrations.m025_natural_tone_map",
]


async def _applied(db: aiosqlite.Connection) -> set[str]:
    cursor = await db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = '_migrations'"
    )
    if await cursor.fetchone() is None:
        return set()
    cursor = await db.execute("SELECT name FROM _migrations")
    return {row[0] for row in await cursor.fetchall()}


async def needs_upgrade(db: aiosqlite.Connection) -> bool:
    """True for an existing library with migrations left to run (not a new one)."""
    applied = await _applied(db)
    return bool(applied) and any(name not in applied for name in MIGRATIONS)


async def run_migrations(db: aiosqlite.Connection) -> None:
    """Run any pending migrations, each one completely or not at all.

    Python's sqlite3 opens a transaction only before INSERT/UPDATE/DELETE, so
    CREATE and ALTER statements used to be saved one by one. A container stopped
    halfway through a migration then failed every later start with "table already
    exists". SQLite can roll back schema changes, so each migration and its
    ``_migrations`` row now share one explicit transaction. Migrations must not
    commit by themselves.
    """
    # Create migrations tracking table if it doesn't exist
    await db.execute("""
        CREATE TABLE IF NOT EXISTS _migrations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            applied_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
    """)
    await db.commit()

    applied = await _applied(db)
    for migration_name in MIGRATIONS:
        if migration_name in applied:
            continue

        module = importlib.import_module(migration_name)
        await db.execute("BEGIN IMMEDIATE")
        try:
            await module.upgrade(db)
            await db.execute(
                "INSERT INTO _migrations (name) VALUES (?)",
                (migration_name,),
            )
            await db.commit()
        except BaseException:
            await db.rollback()
            raise
