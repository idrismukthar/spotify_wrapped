import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from analytics import compute_full_analytics, get_diary_calendar, get_diary_day, get_hour_breakdown
from app import api_analytics, api_export_csv, api_habits, api_stats, api_upload_db
from db import (
    ensure_v2_schema,
    get_connection,
    migrate_legacy_database,
    normalize_utc_timestamp,
    record_listening_event,
    upsert_album_metadata,
)
from fastapi import HTTPException
from import_spotify_export import import_json_payloads


class FakeRequest:
    def __init__(self, body: bytes):
        self._body = body

    async def body(self) -> bytes:
        return self._body


class AnalyticsAndMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmpdir.name) / "test_wrapped.db"

    def tearDown(self):
        self.tmpdir.cleanup()

    def _seed_legacy_db(self):
        conn = sqlite3.connect(str(self.db_path))
        conn.execute(
            """
            CREATE TABLE streams (
                played_at TEXT PRIMARY KEY,
                track_name TEXT,
                artist_name TEXT,
                album_name TEXT,
                ms_played INTEGER
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE artist_genres (
                artist_name TEXT PRIMARY KEY,
                artist_id TEXT,
                genres TEXT
            )
            """
        )
        rows = [
            ("2025-12-26T10:00:00Z", "Track A", "Artist One", "Album X", 180000),
            ("2025-12-31T23:30:00Z", "Midnight Song", "Artist One", "Album X", 200000),  # 2026-01-01 00:30 UTC+1
            ("2026-01-02T14:15:00Z", "Track B", "Artist Two", "Album Y", 210000),
            ("2026-01-02T14:20:00Z", "Track B", "Artist Two", "Album Y", 210000),
            ("2026-02-10T23:45:00Z", "Night Track", "Artist Three", "Album Z", 195000),
        ]
        conn.executemany("INSERT INTO streams VALUES (?, ?, ?, ?, ?)", rows)
        conn.execute("INSERT INTO artist_genres VALUES ('Artist One', 'sp1', 'afrobeats, afropop')")
        conn.execute("INSERT INTO artist_genres VALUES ('Artist Two', 'sp2', 'hip hop')")
        conn.execute("INSERT INTO artist_genres VALUES ('Artist Three', 'not_found', 'unknown')")
        conn.commit()
        conn.close()

    def test_migration_preserves_records_and_separates_unverified_duration(self):
        self._seed_legacy_db()
        res = migrate_legacy_database(self.db_path, create_backup=True)
        self.assertEqual(res["streams_total"], 5)
        self.assertEqual(res["listening_events_total"], 5)
        self.assertTrue(Path(res["backup_path"]).exists())

        # Re-running migration is idempotent
        res2 = migrate_legacy_database(self.db_path, create_backup=False)
        self.assertEqual(res2["migrated_events"], 0)
        self.assertEqual(res2["listening_events_total"], 5)

        analytics = compute_full_analytics(self.db_path, range_name="all", tz_offset_minutes=60)
        self.assertEqual(analytics["overview"]["total_plays"], 5)
        self.assertEqual(analytics["overview"]["unique_artists"], 3)
        self.assertEqual(analytics["overview"]["unique_tracks"], 4)
        # Legacy rows must not be fabricated as measured duration
        self.assertIsNone(analytics["overview"]["measured_listening_hours"])
        self.assertGreater(analytics["overview"]["estimated_track_duration_hours"], 0.0)

    def test_timezone_window_and_first_2026_song(self):
        self._seed_legacy_db()
        migrate_legacy_database(self.db_path, create_backup=False)

        # In UTC+1, 2025-12-31T23:30:00Z falls on 2026-01-01 00:30:00!
        a_utc1 = compute_full_analytics(self.db_path, year=2026, tz_offset_minutes=60)
        self.assertEqual(a_utc1["overview"]["total_plays"], 4)
        self.assertEqual(a_utc1["overview"]["first_play_2026"]["track"], "Midnight Song")

        # In UTC+0, 2025-12-31T23:30:00Z is still in 2025!
        a_utc0 = compute_full_analytics(self.db_path, year=2026, tz_offset_minutes=0)
        self.assertEqual(a_utc0["overview"]["total_plays"], 3)
        self.assertEqual(a_utc0["overview"]["first_play_2026"]["track"], "Track B")

    def test_extended_export_import_deduplication_and_duration_upgrade(self):
        self._seed_legacy_db()
        migrate_legacy_database(self.db_path, create_backup=False)

        extended_payload = [
            {
                "ts": "2026-01-02T14:15:00Z",
                "master_metadata_track_name": "Track B",
                "master_metadata_album_artist_name": "Artist Two",
                "master_metadata_album_album_name": "Album Y",
                "spotify_track_uri": "spotify:track:abc123",
                "ms_played": 120000,
                "platform": "android",
            },
            {
                "ts": "2026-03-01T12:00:00Z",
                "master_metadata_track_name": "Brand New",
                "master_metadata_album_artist_name": "Artist Four",
                "master_metadata_album_album_name": "Album W",
                "spotify_track_uri": "spotify:track:xyz789",
                "ms_played": 90000,
            },
        ]
        summary = import_json_payloads(self.db_path, [("Streaming_History_Audio_2026.json", extended_payload)])
        self.assertEqual(summary["inserted"], 1)  # Brand New inserted; Track B upgraded in-place without duplicating
        self.assertEqual(summary["skipped"], 1)

        analytics = compute_full_analytics(self.db_path, range_name="all", tz_offset_minutes=60)
        self.assertEqual(analytics["overview"]["total_plays"], 6)
        self.assertEqual(analytics["overview"]["measured_events_count"], 2)
        self.assertEqual(analytics["overview"]["measured_listening_ms"], 210000)

    def test_album_exploration_percentage_and_genre_shannon(self):
        self._seed_legacy_db()
        migrate_legacy_database(self.db_path, create_backup=False)
        conn = get_connection(self.db_path)
        upsert_album_metadata(conn, "Album X", "Artist One", total_tracks=10)
        conn.commit()
        conn.close()

        analytics = compute_full_analytics(self.db_path, range_name="all", tz_offset_minutes=60)
        albums = {a["album"]: a for a in analytics["albums"]["top"]}
        # Album X has 2 distinct tracks played (Track A, Midnight Song) out of 10 -> 20.0%
        self.assertEqual(albums["Album X"]["exploration_pct"], 20.0)
        # Album Y has unknown total_tracks -> must be None, never invented
        self.assertIsNone(albums["Album Y"]["exploration_pct"])
        # 'unknown' genre must not appear in top genres
        genre_names = [g["raw_genre"] for g in analytics["genres"]["top"]]
        self.assertNotIn("unknown", genre_names)
        self.assertGreater(analytics["genres"]["shannon_diversity_index"], 0.0)

    def test_empty_window_and_diary_and_hour_breakdown(self):
        self._seed_legacy_db()
        migrate_legacy_database(self.db_path, create_backup=False)

        empty = compute_full_analytics(self.db_path, year=2019)
        self.assertEqual(empty["overview"]["total_plays"], 0)
        self.assertEqual(empty["personality"]["primary"]["id"], "silent")

        cal = get_diary_calendar(self.db_path, "2026-01", tz_offset_minutes=60)
        self.assertEqual(cal["total_plays"], 3)
        day = get_diary_day(self.db_path, "2026-01-02", tz_offset_minutes=60)
        self.assertEqual(day["total_plays"], 2)
        hr = get_hour_breakdown(self.db_path, 15, year=2026, tz_offset_minutes=60)  # 14:15Z -> 15:15 in UTC+1
        self.assertEqual(hr["total_plays"], 2)

    def test_upload_db_rejects_invalid_bytes(self):
        with self.assertRaises(HTTPException) as ctx:
            asyncio.run(api_upload_db(FakeRequest(b"not a sqlite file"), filename="bad.db"))
        self.assertEqual(ctx.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
