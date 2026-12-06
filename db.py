import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

BASE_DIR = Path(__file__).resolve().parent
DEFAULT_DB_PATH = BASE_DIR / "spotify_wrapped.db"
DEFAULT_PODCAST_DB_PATH = BASE_DIR / "podcasts.db"
UPLOADS_DIR = BASE_DIR / "uploads"


def normalize_utc_timestamp(value: str) -> str:
    """Normalize supported Spotify timestamp formats into canonical ISO-8601 UTC ('...Z')."""
    text = str(value).strip()
    if not text:
        raise ValueError("Empty timestamp")

    if text.endswith("Z"):
        dt = datetime.fromisoformat(text[:-1] + "+00:00")
        return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")

    try:
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        return dt.isoformat().replace("+00:00", "Z")
    except ValueError:
        pass

    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            return dt.isoformat().replace("+00:00", "Z")
        except ValueError:
            continue

    raise ValueError(f"Unrecognized timestamp format: {value}")


def parse_utc_datetime(value: str) -> datetime:
    """Parse an ISO-8601 timestamp into a timezone-aware UTC datetime."""
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def make_artist_key(name: str, spotify_id: Optional[str] = None) -> str:
    if spotify_id and spotify_id not in ("not_found", ""):
        return f"sp:{spotify_id}"
    norm = " ".join((name or "Unknown Artist").strip().lower().split())
    return f"name:{norm}"


def make_album_key(name: str, primary_artist: str, spotify_id: Optional[str] = None) -> str:
    if spotify_id:
        return f"sp:{spotify_id}"
    a_norm = " ".join((name or "Unknown Album").strip().lower().split())
    p_norm = " ".join((primary_artist or "Unknown Artist").strip().lower().split())
    return f"name:{a_norm}::{p_norm}"


def make_track_key(
    name: str,
    primary_artist: str,
    album_name: Optional[str] = None,
    spotify_id: Optional[str] = None,
) -> str:
    if spotify_id:
        return f"sp:{spotify_id}"
    t_norm = " ".join((name or "Unknown").strip().lower().split())
    p_norm = " ".join((primary_artist or "Unknown Artist").strip().lower().split())
    al_norm = " ".join((album_name or "Unknown Album").strip().lower().split())
    return f"name:{t_norm}::{p_norm}::{al_norm}"


def make_event_key(played_at_utc: str, track_name: str, primary_artist: str) -> str:
    """Deterministic event deduplication key across API syncs and exports."""
    raw = "|".join([
        played_at_utc.strip(),
        " ".join((track_name or "").strip().lower().split()),
        " ".join((primary_artist or "").strip().lower().split()),
    ])
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def backup_database(db_path: Path, label: str = "pre_v2") -> Optional[Path]:
    """Create a safety backup before running schema migrations if not already present."""
    if not db_path.exists():
        return None
    backup_path = db_path.with_name(f"{db_path.name}.{label}.bak")
    if not backup_path.exists():
        shutil.copy2(db_path, backup_path)
    return backup_path


def get_connection(db_path: Optional[Path] = None) -> sqlite3.Connection:
    target = Path(db_path or DEFAULT_DB_PATH)
    conn = sqlite3.connect(str(target), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    return conn


def ensure_v2_schema(conn: sqlite3.Connection) -> None:
    """Create all v2 relational tables and indexes idempotently while keeping legacy tables."""
    cursor = conn.cursor()

    # Preserve legacy tables for backward compatibility
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS streams (
            played_at TEXT PRIMARY KEY,
            track_name TEXT,
            artist_name TEXT,
            album_name TEXT,
            ms_played INTEGER
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_genres (
            artist_name TEXT PRIMARY KEY,
            artist_id TEXT,
            genres TEXT
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artists (
            artist_key TEXT PRIMARY KEY,
            spotify_id TEXT,
            name TEXT NOT NULL,
            image_url TEXT,
            popularity INTEGER,
            followers INTEGER,
            genres TEXT,
            metadata_status TEXT DEFAULT 'partial',
            updated_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS albums (
            album_key TEXT PRIMARY KEY,
            spotify_id TEXT,
            name TEXT NOT NULL,
            primary_artist_name TEXT,
            release_date TEXT,
            total_tracks INTEGER,
            image_url TEXT,
            metadata_status TEXT DEFAULT 'partial',
            updated_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS tracks (
            track_key TEXT PRIMARY KEY,
            spotify_id TEXT,
            name TEXT NOT NULL,
            primary_artist_name TEXT,
            album_key TEXT,
            album_name TEXT,
            duration_ms INTEGER,
            popularity INTEGER,
            spotify_uri TEXT,
            preview_url TEXT,
            preview_source TEXT,
            metadata_status TEXT DEFAULT 'partial',
            updated_at TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS listening_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            event_key TEXT UNIQUE NOT NULL,
            played_at_utc TEXT NOT NULL,
            track_key TEXT,
            track_id TEXT,
            track_name TEXT NOT NULL,
            primary_artist_name TEXT NOT NULL,
            all_artists_json TEXT,
            album_key TEXT,
            album_id TEXT,
            album_name TEXT,
            spotify_uri TEXT,
            actual_ms_played INTEGER,
            track_duration_ms INTEGER,
            duration_source TEXT NOT NULL DEFAULT 'unknown',
            source TEXT NOT NULL DEFAULT 'legacy_streams',
            metadata_status TEXT NOT NULL DEFAULT 'partial',
            skipped INTEGER,
            platform TEXT,
            conn_country TEXT,
            shuffle INTEGER,
            reason_start TEXT,
            reason_end TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS genres (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS artist_genres_rel (
            artist_key TEXT NOT NULL,
            genre_id INTEGER NOT NULL,
            PRIMARY KEY (artist_key, genre_id)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS track_artists (
            track_key TEXT NOT NULL,
            artist_key TEXT NOT NULL,
            artist_name TEXT NOT NULL,
            position INTEGER DEFAULT 0,
            PRIMARY KEY (track_key, artist_key)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS album_tracks (
            album_key TEXT NOT NULL,
            track_key TEXT NOT NULL,
            track_name TEXT NOT NULL,
            PRIMARY KEY (album_key, track_key)
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS podcast_events (
            event_key TEXT PRIMARY KEY,
            played_at_utc TEXT NOT NULL,
            episode_name TEXT NOT NULL,
            show_name TEXT,
            publisher TEXT,
            spotify_uri TEXT,
            actual_ms_played INTEGER,
            episode_duration_ms INTEGER,
            duration_source TEXT DEFAULT 'unknown',
            source TEXT DEFAULT 'api_recent'
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sync_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ran_at_utc TEXT NOT NULL,
            source TEXT NOT NULL,
            status TEXT NOT NULL,
            tracks_added INTEGER DEFAULT 0,
            podcasts_added INTEGER DEFAULT 0,
            message TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS import_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at_utc TEXT NOT NULL,
            finished_at_utc TEXT,
            filename TEXT,
            format_detected TEXT,
            inserted_count INTEGER DEFAULT 0,
            skipped_count INTEGER DEFAULT 0,
            invalid_count INTEGER DEFAULT 0,
            status TEXT NOT NULL,
            details TEXT
        )
    """)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version TEXT PRIMARY KEY,
            applied_at_utc TEXT NOT NULL
        )
    """)

    # Indexes for fast analytics queries
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_played_at ON listening_events(played_at_utc)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_artist ON listening_events(primary_artist_name)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_track_key ON listening_events(track_key)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_album_key ON listening_events(album_key)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_events_source ON listening_events(source)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_artists_name ON artists(name)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_artists_lower_name ON artists(lower(name))")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_albums_name ON albums(name)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_tracks_name ON tracks(name)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_podcast_played_at ON podcast_events(played_at_utc)")
    conn.commit()


def sync_artist_genre_relations(conn: sqlite3.Connection, artist_key: str, genres_list: list[str]) -> None:
    cursor = conn.cursor()
    cursor.execute("DELETE FROM artist_genres_rel WHERE artist_key = ?", (artist_key,))
    for g in genres_list:
        clean = g.strip().lower()
        if not clean or clean in ("unknown", "not_found"):
            continue
        cursor.execute("INSERT OR IGNORE INTO genres (name) VALUES (?)", (clean,))
        row = cursor.execute("SELECT id FROM genres WHERE name = ?", (clean,)).fetchone()
        if row:
            cursor.execute(
                "INSERT OR IGNORE INTO artist_genres_rel (artist_key, genre_id) VALUES (?, ?)",
                (artist_key, row[0]),
            )


def upsert_artist_metadata(
    conn: sqlite3.Connection,
    name: str,
    spotify_id: Optional[str] = None,
    image_url: Optional[str] = None,
    popularity: Optional[int] = None,
    followers: Optional[int] = None,
    genres: Optional[list[str]] = None,
    metadata_status: str = "partial",
) -> str:
    """Insert or enrich an artist row and keep legacy artist_genres updated."""
    cursor = conn.cursor()
    clean_name = (name or "Unknown Artist").strip()
    sp_id = spotify_id if spotify_id and spotify_id != "not_found" else None

    # Reuse existing artist_key by spotify_id or name if present
    existing = None
    if sp_id:
        existing = cursor.execute(
            "SELECT artist_key, image_url, popularity, followers, genres, metadata_status FROM artists WHERE spotify_id = ? LIMIT 1",
            (sp_id,),
        ).fetchone()
    if not existing:
        existing = cursor.execute(
            "SELECT artist_key, image_url, popularity, followers, genres, metadata_status FROM artists WHERE lower(name) = lower(?) LIMIT 1",
            (clean_name,),
        ).fetchone()

    artist_key = existing["artist_key"] if existing else make_artist_key(clean_name, sp_id)
    genres_list = [g.strip() for g in (genres or []) if g and g.strip()]
    genres_str = ", ".join(genres_list) if genres_list else None

    if existing:
        new_image = image_url or existing["image_url"]
        new_pop = popularity if popularity is not None else existing["popularity"]
        new_fol = followers if followers is not None else existing["followers"]
        new_genres = genres_str if genres_str is not None else existing["genres"]
        new_status = "complete" if (new_image and (new_genres is not None or metadata_status == "complete")) else existing["metadata_status"]
        cursor.execute(
            """
            UPDATE artists
            SET spotify_id = COALESCE(?, spotify_id),
                name = ?,
                image_url = ?,
                popularity = ?,
                followers = ?,
                genres = ?,
                metadata_status = ?,
                updated_at = ?
            WHERE artist_key = ?
            """,
            (sp_id, clean_name, new_image, new_pop, new_fol, new_genres, new_status, utc_now_iso(), artist_key),
        )
    else:
        cursor.execute(
            """
            INSERT OR IGNORE INTO artists
            (artist_key, spotify_id, name, image_url, popularity, followers, genres, metadata_status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (artist_key, sp_id, clean_name, image_url, popularity, followers, genres_str, metadata_status, utc_now_iso()),
        )

    if genres_list:
        sync_artist_genre_relations(conn, artist_key, genres_list)
        cursor.execute(
            """
            INSERT OR REPLACE INTO artist_genres (artist_name, artist_id, genres)
            VALUES (?, ?, ?)
            """,
            (clean_name, sp_id or "unknown", ", ".join(genres_list)),
        )
    return artist_key


def upsert_album_metadata(
    conn: sqlite3.Connection,
    name: str,
    primary_artist_name: str,
    spotify_id: Optional[str] = None,
    release_date: Optional[str] = None,
    total_tracks: Optional[int] = None,
    image_url: Optional[str] = None,
    metadata_status: str = "partial",
) -> str:
    cursor = conn.cursor()
    clean_name = (name or "Unknown Album").strip()
    clean_artist = (primary_artist_name or "Unknown Artist").strip()

    existing = None
    if spotify_id:
        existing = cursor.execute(
            "SELECT album_key, release_date, total_tracks, image_url, metadata_status FROM albums WHERE spotify_id = ? LIMIT 1",
            (spotify_id,),
        ).fetchone()
    if not existing:
        existing = cursor.execute(
            "SELECT album_key, release_date, total_tracks, image_url, metadata_status FROM albums WHERE lower(name) = lower(?) AND lower(primary_artist_name) = lower(?) LIMIT 1",
            (clean_name, clean_artist),
        ).fetchone()

    album_key = existing["album_key"] if existing else make_album_key(clean_name, clean_artist, spotify_id)

    if existing:
        new_rel = release_date or existing["release_date"]
        new_tot = total_tracks if total_tracks is not None else existing["total_tracks"]
        new_img = image_url or existing["image_url"]
        new_status = "complete" if (new_img and new_tot is not None) else existing["metadata_status"]
        cursor.execute(
            """
            UPDATE albums
            SET spotify_id = COALESCE(?, spotify_id),
                name = ?,
                primary_artist_name = ?,
                release_date = ?,
                total_tracks = ?,
                image_url = ?,
                metadata_status = ?,
                updated_at = ?
            WHERE album_key = ?
            """,
            (spotify_id, clean_name, clean_artist, new_rel, new_tot, new_img, new_status, utc_now_iso(), album_key),
        )
    else:
        cursor.execute(
            """
            INSERT OR IGNORE INTO albums
            (album_key, spotify_id, name, primary_artist_name, release_date, total_tracks, image_url, metadata_status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (album_key, spotify_id, clean_name, clean_artist, release_date, total_tracks, image_url, metadata_status, utc_now_iso()),
        )
    return album_key


def upsert_track_metadata(
    conn: sqlite3.Connection,
    name: str,
    primary_artist_name: str,
    album_name: str,
    album_key: Optional[str] = None,
    spotify_id: Optional[str] = None,
    duration_ms: Optional[int] = None,
    popularity: Optional[int] = None,
    spotify_uri: Optional[str] = None,
    preview_url: Optional[str] = None,
    preview_source: Optional[str] = None,
    artists_info: Optional[list[dict]] = None,
    metadata_status: str = "partial",
) -> str:
    cursor = conn.cursor()
    clean_name = (name or "Unknown").strip()
    clean_artist = (primary_artist_name or "Unknown Artist").strip()
    clean_album = (album_name or "Unknown Album").strip()

    existing = None
    if spotify_id:
        existing = cursor.execute(
            "SELECT track_key, album_key, duration_ms, popularity, spotify_uri, preview_url, preview_source, metadata_status FROM tracks WHERE spotify_id = ? LIMIT 1",
            (spotify_id,),
        ).fetchone()
    if not existing:
        existing = cursor.execute(
            "SELECT track_key, album_key, duration_ms, popularity, spotify_uri, preview_url, preview_source, metadata_status FROM tracks WHERE lower(name) = lower(?) AND lower(primary_artist_name) = lower(?) AND lower(album_name) = lower(?) LIMIT 1",
            (clean_name, clean_artist, clean_album),
        ).fetchone()

    track_key = existing["track_key"] if existing else make_track_key(clean_name, clean_artist, clean_album, spotify_id)

    if existing:
        new_album_key = album_key or existing["album_key"]
        new_dur = duration_ms if duration_ms is not None else existing["duration_ms"]
        new_pop = popularity if popularity is not None else existing["popularity"]
        new_uri = spotify_uri or existing["spotify_uri"]
        new_prev = preview_url or existing["preview_url"]
        new_prev_src = preview_source or existing["preview_source"]
        new_status = "complete" if (spotify_id and new_dur) else existing["metadata_status"]
        cursor.execute(
            """
            UPDATE tracks
            SET spotify_id = COALESCE(?, spotify_id),
                name = ?,
                primary_artist_name = ?,
                album_key = ?,
                album_name = ?,
                duration_ms = ?,
                popularity = ?,
                spotify_uri = ?,
                preview_url = ?,
                preview_source = ?,
                metadata_status = ?,
                updated_at = ?
            WHERE track_key = ?
            """,
            (
                spotify_id,
                clean_name,
                clean_artist,
                new_album_key,
                clean_album,
                new_dur,
                new_pop,
                new_uri,
                new_prev,
                new_prev_src,
                new_status,
                utc_now_iso(),
                track_key,
            ),
        )
    else:
        cursor.execute(
            """
            INSERT OR IGNORE INTO tracks
            (track_key, spotify_id, name, primary_artist_name, album_key, album_name, duration_ms, popularity, spotify_uri, preview_url, preview_source, metadata_status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                track_key,
                spotify_id,
                clean_name,
                clean_artist,
                album_key,
                clean_album,
                duration_ms,
                popularity,
                spotify_uri,
                preview_url,
                preview_source,
                metadata_status,
                utc_now_iso(),
            ),
        )

    if album_key:
        cursor.execute(
            "INSERT OR IGNORE INTO album_tracks (album_key, track_key, track_name) VALUES (?, ?, ?)",
            (album_key, track_key, clean_name),
        )

    if artists_info:
        for idx, info in enumerate(artists_info):
            a_name = (info.get("name") or clean_artist).strip()
            a_id = info.get("id")
            a_key = upsert_artist_metadata(conn, a_name, spotify_id=a_id)
            cursor.execute(
                "INSERT OR IGNORE INTO track_artists (track_key, artist_key, artist_name, position) VALUES (?, ?, ?, ?)",
                (track_key, a_key, a_name, idx),
            )
    else:
        a_key = upsert_artist_metadata(conn, clean_artist)
        cursor.execute(
            "INSERT OR IGNORE INTO track_artists (track_key, artist_key, artist_name, position) VALUES (?, ?, ?, 0)",
            (track_key, a_key, clean_artist),
        )

    return track_key


def record_listening_event(
    conn: sqlite3.Connection,
    played_at: str,
    track_name: str,
    primary_artist_name: str,
    album_name: str = "Unknown Album",
    *,
    track_id: Optional[str] = None,
    album_id: Optional[str] = None,
    all_artists: Optional[list[dict]] = None,
    spotify_uri: Optional[str] = None,
    actual_ms_played: Optional[int] = None,
    track_duration_ms: Optional[int] = None,
    duration_source: str = "unknown",
    source: str = "api_recent",
    metadata_status: str = "partial",
    skipped: Optional[bool] = None,
    platform: Optional[str] = None,
    conn_country: Optional[str] = None,
    shuffle: Optional[bool] = None,
    reason_start: Optional[str] = None,
    reason_end: Optional[str] = None,
    album_image_url: Optional[str] = None,
    album_release_date: Optional[str] = None,
    album_total_tracks: Optional[int] = None,
    track_popularity: Optional[int] = None,
    preview_url: Optional[str] = None,
    also_write_legacy: bool = True,
) -> bool:
    """
    Insert a listening event safely without overwriting historical data on conflict,
    except upgrading unverified legacy duration/metadata when an exact export/API match arrives.
    """
    played_at_utc = normalize_utc_timestamp(played_at)
    clean_track = (track_name or "Unknown").strip()
    clean_artist = (primary_artist_name or "Unknown Artist").strip()
    clean_album = (album_name or "Unknown Album").strip()
    event_key = make_event_key(played_at_utc, clean_track, clean_artist)

    album_key = upsert_album_metadata(
        conn,
        clean_album,
        clean_artist,
        spotify_id=album_id,
        release_date=album_release_date,
        total_tracks=album_total_tracks,
        image_url=album_image_url,
        metadata_status="complete" if (album_id and album_image_url) else "partial",
    )
    track_key = upsert_track_metadata(
        conn,
        clean_track,
        clean_artist,
        clean_album,
        album_key=album_key,
        spotify_id=track_id,
        duration_ms=track_duration_ms,
        popularity=track_popularity,
        spotify_uri=spotify_uri,
        preview_url=preview_url,
        preview_source="spotify" if preview_url else None,
        artists_info=all_artists,
        metadata_status=metadata_status,
    )

    artists_json = json.dumps(all_artists or [{"name": clean_artist, "id": None}], ensure_ascii=False)
    cursor = conn.cursor()
    existing = cursor.execute(
        "SELECT id, duration_source, track_id, spotify_uri FROM listening_events WHERE event_key = ?",
        (event_key,),
    ).fetchone()

    if existing:
        # Upgrade legacy unverified records if a measured export or richer API record matches the exact play
        if existing["duration_source"] in ("legacy_unverified", "unknown") and duration_source == "measured_export":
            cursor.execute(
                """
                UPDATE listening_events
                SET actual_ms_played = ?,
                    duration_source = 'measured_export',
                    source = ?,
                    track_id = COALESCE(?, track_id),
                    album_id = COALESCE(?, album_id),
                    spotify_uri = COALESCE(?, spotify_uri),
                    skipped = COALESCE(?, skipped),
                    platform = COALESCE(?, platform),
                    conn_country = COALESCE(?, conn_country),
                    shuffle = COALESCE(?, shuffle),
                    reason_start = COALESCE(?, reason_start),
                    reason_end = COALESCE(?, reason_end),
                    track_key = COALESCE(?, track_key),
                    album_key = COALESCE(?, album_key)
                WHERE id = ?
                """,
                (
                    actual_ms_played,
                    source,
                    track_id,
                    album_id,
                    spotify_uri,
                    int(skipped) if skipped is not None else None,
                    platform,
                    conn_country,
                    int(shuffle) if shuffle is not None else None,
                    reason_start,
                    reason_end,
                    track_key,
                    album_key,
                    existing["id"],
                ),
            )
        return False

    cursor.execute(
        """
        INSERT INTO listening_events (
            event_key, played_at_utc, track_key, track_id, track_name,
            primary_artist_name, all_artists_json, album_key, album_id, album_name,
            spotify_uri, actual_ms_played, track_duration_ms, duration_source,
            source, metadata_status, skipped, platform, conn_country, shuffle,
            reason_start, reason_end
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            event_key,
            played_at_utc,
            track_key,
            track_id,
            clean_track,
            clean_artist,
            artists_json,
            album_key,
            album_id,
            clean_album,
            spotify_uri,
            actual_ms_played,
            track_duration_ms,
            duration_source,
            source,
            metadata_status,
            int(skipped) if skipped is not None else None,
            platform,
            conn_country,
            int(shuffle) if shuffle is not None else None,
            reason_start,
            reason_end,
        ),
    )

    if also_write_legacy:
        legacy_ms = actual_ms_played if actual_ms_played is not None else (track_duration_ms or 0)
        cursor.execute(
            "INSERT OR IGNORE INTO streams (played_at, track_name, artist_name, album_name, ms_played) VALUES (?, ?, ?, ?, ?)",
            (played_at_utc, clean_track, clean_artist, clean_album, legacy_ms),
        )

    return True


def migrate_legacy_database(db_path: Path, podcast_db_path: Optional[Path] = None, create_backup: bool = True) -> dict:
    """
    Safely migrate legacy streams, artist_genres, and podcasts.db into the v2 relational schema.
    Idempotent and preserves all existing records.
    """
    if create_backup:
        backup_path = backup_database(db_path, label="pre_v2")
    else:
        backup_path = None

    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    cursor = conn.cursor()

    # Check if already migrated at the same row count
    already = cursor.execute("SELECT 1 FROM schema_migrations WHERE version = 'v2_initial'").fetchone()
    streams_total = cursor.execute("SELECT COUNT(*) FROM streams").fetchone()[0]
    events_total = cursor.execute("SELECT COUNT(*) FROM listening_events").fetchone()[0]

    migrated_events = 0
    migrated_artists = 0
    migrated_podcasts = 0

    if not already or events_total < streams_total:
        # 1. Migrate artist_genres into artists + genres + artist_genres_rel
        ag_rows = cursor.execute("SELECT artist_name, artist_id, genres FROM artist_genres").fetchall()
        for row in ag_rows:
            a_name = (row["artist_name"] or "").strip()
            if not a_name:
                continue
            sp_id = row["artist_id"] if row["artist_id"] not in ("not_found", "unknown", None, "") else None
            raw_genres = row["genres"] or ""
            g_list = [g.strip() for g in raw_genres.split(",") if g.strip() and g.strip().lower() not in ("unknown", "not_found")]
            upsert_artist_metadata(
                conn,
                a_name,
                spotify_id=sp_id,
                genres=g_list,
                metadata_status="partial",
            )
            migrated_artists += 1

        # 2. Bulk-migrate streams -> listening_events, tracks, albums, artists
        existing_keys = set(
            r[0] for r in cursor.execute("SELECT event_key FROM listening_events").fetchall()
        )
        existing_artists = {}
        for r in cursor.execute("SELECT artist_key, name FROM artists").fetchall():
            existing_artists[r["name"].strip().lower()] = r["artist_key"]

        existing_albums = {}
        for r in cursor.execute("SELECT album_key, name, primary_artist_name FROM albums").fetchall():
            existing_albums[(r["name"].strip().lower(), (r["primary_artist_name"] or "").strip().lower())] = r["album_key"]

        existing_tracks = {}
        for r in cursor.execute("SELECT track_key, name, primary_artist_name, album_name FROM tracks").fetchall():
            existing_tracks[(
                r["name"].strip().lower(),
                (r["primary_artist_name"] or "").strip().lower(),
                (r["album_name"] or "").strip().lower(),
            )] = r["track_key"]

        now_iso = utc_now_iso()
        new_artists = []
        new_albums = []
        new_tracks = []
        new_album_tracks = []
        new_track_artists = []
        new_events = []

        stream_rows = cursor.execute("SELECT played_at, track_name, artist_name, album_name, ms_played FROM streams").fetchall()
        for r in stream_rows:
            try:
                played_at_utc = normalize_utc_timestamp(r["played_at"])
            except Exception:
                continue
            t_name = (r["track_name"] or "Unknown").strip()
            a_name = (r["artist_name"] or "Unknown Artist").strip()
            al_name = (r["album_name"] or "Unknown Album").strip()
            ms = r["ms_played"]

            ev_key = make_event_key(played_at_utc, t_name, a_name)
            if ev_key in existing_keys:
                continue
            existing_keys.add(ev_key)

            a_low = a_name.lower()
            if a_low not in existing_artists:
                a_key = make_artist_key(a_name)
                existing_artists[a_low] = a_key
                new_artists.append((a_key, None, a_name, None, None, None, None, "partial", now_iso))
            else:
                a_key = existing_artists[a_low]

            al_pair = (al_name.lower(), a_low)
            if al_pair not in existing_albums:
                al_key = make_album_key(al_name, a_name)
                existing_albums[al_pair] = al_key
                new_albums.append((al_key, None, al_name, a_name, None, None, None, "partial", now_iso))
            else:
                al_key = existing_albums[al_pair]

            tr_triple = (t_name.lower(), a_low, al_name.lower())
            if tr_triple not in existing_tracks:
                tr_key = make_track_key(t_name, a_name, al_name)
                existing_tracks[tr_triple] = tr_key
                new_tracks.append((tr_key, None, t_name, a_name, al_key, al_name, ms if ms and ms > 0 else None, None, None, None, None, "partial", now_iso))
                new_album_tracks.append((al_key, tr_key, t_name))
                new_track_artists.append((tr_key, a_key, a_name, 0))
            else:
                tr_key = existing_tracks[tr_triple]

            if ms is not None and ms == 0:
                actual_ms = 0
                track_dur = None
                dur_src = "measured_zero"
            else:
                actual_ms = None
                track_dur = ms if (ms is not None and ms > 0) else None
                dur_src = "legacy_unverified" if track_dur else "unknown"

            artists_json = json.dumps([{"name": a_name, "id": None}], ensure_ascii=False)
            new_events.append((
                ev_key, played_at_utc, tr_key, None, t_name, a_name, artists_json,
                al_key, None, al_name, None, actual_ms, track_dur, dur_src,
                "legacy_streams", "partial", None, None, None, None, None, None
            ))

        if new_artists:
            cursor.executemany(
                "INSERT OR IGNORE INTO artists (artist_key, spotify_id, name, image_url, popularity, followers, genres, metadata_status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                new_artists,
            )
        if new_albums:
            cursor.executemany(
                "INSERT OR IGNORE INTO albums (album_key, spotify_id, name, primary_artist_name, release_date, total_tracks, image_url, metadata_status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                new_albums,
            )
        if new_tracks:
            cursor.executemany(
                "INSERT OR IGNORE INTO tracks (track_key, spotify_id, name, primary_artist_name, album_key, album_name, duration_ms, popularity, spotify_uri, preview_url, preview_source, metadata_status, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                new_tracks,
            )
        if new_album_tracks:
            cursor.executemany("INSERT OR IGNORE INTO album_tracks (album_key, track_key, track_name) VALUES (?, ?, ?)", new_album_tracks)
        if new_track_artists:
            cursor.executemany("INSERT OR IGNORE INTO track_artists (track_key, artist_key, artist_name, position) VALUES (?, ?, ?, ?)", new_track_artists)
        if new_events:
            cursor.executemany(
                """
                INSERT OR IGNORE INTO listening_events (
                    event_key, played_at_utc, track_key, track_id, track_name,
                    primary_artist_name, all_artists_json, album_key, album_id, album_name,
                    spotify_uri, actual_ms_played, track_duration_ms, duration_source,
                    source, metadata_status, skipped, platform, conn_country, shuffle,
                    reason_start, reason_end
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                new_events,
            )
            migrated_events = len(new_events)

        # 3. Migrate podcasts.db if it exists and has rows
        pod_path = podcast_db_path or DEFAULT_PODCAST_DB_PATH
        if pod_path.exists():
            try:
                pconn = sqlite3.connect(str(pod_path))
                pconn.row_factory = sqlite3.Row
                p_tables = [r[0] for r in pconn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
                if "podcast_streams" in p_tables:
                    for pr in pconn.execute("SELECT played_at, episode_name, show_name, publisher, ms_played FROM podcast_streams").fetchall():
                        try:
                            p_utc = normalize_utc_timestamp(pr["played_at"])
                        except Exception:
                            continue
                        ep = (pr["episode_name"] or "Unknown Episode").strip()
                        sh = (pr["show_name"] or "Unknown Podcast").strip()
                        pub = (pr["publisher"] or "Unknown Publisher").strip()
                        ev_key = make_event_key(p_utc, ep, sh)
                        cursor.execute(
                            """
                            INSERT OR IGNORE INTO podcast_events
                            (event_key, played_at_utc, episode_name, show_name, publisher, spotify_uri, actual_ms_played, episode_duration_ms, duration_source, source)
                            VALUES (?, ?, ?, ?, ?, NULL, NULL, ?, 'legacy_unverified', 'legacy_podcasts')
                            """,
                            (ev_key, p_utc, ep, sh, pub, pr["ms_played"]),
                        )
                        if cursor.rowcount:
                            migrated_podcasts += 1
                pconn.close()
            except Exception:
                pass

        cursor.execute(
            "INSERT OR REPLACE INTO schema_migrations (version, applied_at_utc) VALUES ('v2_initial', ?)",
            (now_iso,),
        )
        conn.commit()

    total_events_after = cursor.execute("SELECT COUNT(*) FROM listening_events").fetchone()[0]
    conn.close()

    return {
        "backup_path": str(backup_path) if backup_path else None,
        "streams_total": streams_total,
        "listening_events_total": total_events_after,
        "migrated_events": migrated_events,
        "migrated_artists": migrated_artists,
        "migrated_podcasts": migrated_podcasts,
    }
