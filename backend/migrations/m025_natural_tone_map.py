"""Let the new default tone map reach servers whose owner never chose one.

The Settings form saves its fields together, so setting only the Special K folder
also stored the old default, ``reinhard`` at exposure 1.0. That pair can't be told
from a deliberate choice, and picking Reinhard again takes one click, so it goes.
ACES, hard clip and any other exposure are clearly chosen and stay.

No schema change. An older release falls back to Reinhard without the rows.
"""

import aiosqlite


async def upgrade(db: aiosqlite.Connection) -> None:
    await db.execute(
        """DELETE FROM app_settings
           WHERE key IN ('tone_map_algorithm', 'tone_map_exposure')
             AND EXISTS (SELECT 1 FROM app_settings
                         WHERE key = 'tone_map_algorithm' AND value = 'reinhard')
             AND NOT EXISTS (SELECT 1 FROM app_settings
                             WHERE key = 'tone_map_exposure' AND CAST(value AS REAL) != 1.0)"""
    )
