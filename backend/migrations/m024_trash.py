"""A trash for deleted games and screenshots.

Deleting used to be final for a screenshot and half-done for a game: rows gone,
files left behind. Now both keep what is needed to bring them back: the rows as
JSON here and the files where they are, until the trash is emptied.

``deleted_screenshots`` also learns the Steam id, so an import doesn't download a
deleted screenshot again only to throw it away.

New tables and one nullable column: older releases ignore them.
"""

import aiosqlite


async def upgrade(db: aiosqlite.Connection) -> None:
    # One row per delete: a game, a selection of captures, or one file of a capture.
    await db.execute(
        """CREATE TABLE trash_items (
               id           INTEGER PRIMARY KEY AUTOINCREMENT,
               kind         TEXT NOT NULL CHECK(kind IN ('game', 'captures', 'file')),
               game_id      INTEGER NOT NULL,
               game_name    TEXT NOT NULL,
               steam_app_id INTEGER,
               game_row     TEXT NOT NULL,
               related      TEXT NOT NULL DEFAULT '{}',
               deleted_at   TEXT NOT NULL DEFAULT (datetime('now'))
           )"""
    )
    await db.execute(
        """CREATE TABLE trash_files (
               id            INTEGER PRIMARY KEY AUTOINCREMENT,
               trash_id      INTEGER NOT NULL REFERENCES trash_items(id) ON DELETE CASCADE,
               screenshot_id INTEGER NOT NULL,
               capture_key   INTEGER NOT NULL,
               rejoin_id     INTEGER,
               sha256_hash   TEXT,
               file_size     INTEGER,
               row           TEXT NOT NULL,
               annotations   TEXT NOT NULL DEFAULT '[]',
               share_links   TEXT NOT NULL DEFAULT '[]'
           )"""
    )
    await db.execute("CREATE INDEX idx_trash_files_item ON trash_files(trash_id, capture_key)")
    await db.execute("CREATE INDEX idx_trash_files_hash ON trash_files(sha256_hash)")
    await db.execute("ALTER TABLE deleted_screenshots ADD COLUMN steam_screenshot_id TEXT")
    await db.execute(
        "CREATE INDEX idx_deleted_screenshots_steam ON deleted_screenshots(steam_screenshot_id)"
    )
