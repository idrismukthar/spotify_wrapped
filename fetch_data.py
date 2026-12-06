import sqlite3
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from db import (
    DEFAULT_DB_PATH,
    DEFAULT_PODCAST_DB_PATH,
    ensure_v2_schema,
    get_connection,
    make_event_key,
    normalize_utc_timestamp,
    record_listening_event,
    upsert_artist_metadata,
    utc_now_iso,
)
from spotify_auth import get_spotify_client

load_dotenv()


def _best_image_url(images: Optional[list[dict]]) -> Optional[str]:
    if not images:
        return None
    return images[0].get("url")


def save_podcast_stream(
    played_at: str,
    episode_name: str,
    show_name: str,
    publisher: str,
    ms_played: Optional[int],
    spotify_uri: Optional[str] = None,
    db_path: Path = DEFAULT_DB_PATH,
    podcast_db_path: Path = DEFAULT_PODCAST_DB_PATH,
    duration_source: str = "track_duration_api",
    source: str = "api_recent",
) -> bool:
    played_at_utc = normalize_utc_timestamp(played_at)
    ev_key = make_event_key(played_at_utc, episode_name, show_name)

    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    cur = conn.cursor()
    cur.execute(
        """
        INSERT OR IGNORE INTO podcast_events (
            event_key, played_at_utc, episode_name, show_name, publisher,
            spotify_uri, actual_ms_played, episode_duration_ms, duration_source, source
        ) VALUES (?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
        """,
        (ev_key, played_at_utc, episode_name, show_name, publisher, spotify_uri, ms_played, duration_source, source),
    )
    inserted = cur.rowcount > 0
    conn.commit()
    conn.close()

    # Maintain legacy podcasts.db compatibility
    pconn = sqlite3.connect(str(podcast_db_path))
    pcur = pconn.cursor()
    pcur.execute(
        """
        CREATE TABLE IF NOT EXISTS podcast_streams (
            played_at TEXT PRIMARY KEY,
            episode_name TEXT,
            show_name TEXT,
            publisher TEXT,
            ms_played INTEGER
        )
        """
    )
    try:
        pcur.execute(
            "INSERT INTO podcast_streams VALUES (?, ?, ?, ?, ?)",
            (played_at_utc, episode_name, show_name, publisher, ms_played or 0),
        )
        pconn.commit()
    except sqlite3.IntegrityError:
        pass
    finally:
        pconn.close()

    if inserted:
        print(f"🎙️ Added Podcast Episode: {episode_name} ({show_name})")
    return inserted


def _enrich_artists_batch(conn: sqlite3.Connection, sp, artist_ids: set[str]) -> None:
    """Fetch artist images, genres, popularity, and followers in batches of 50."""
    if not artist_ids:
        return
    cur = conn.cursor()
    missing_ids = []
    for aid in sorted(artist_ids):
        row = cur.execute(
            "SELECT image_url, genres, metadata_status FROM artists WHERE spotify_id = ? LIMIT 1",
            (aid,),
        ).fetchone()
        if not row or not row["image_url"] or row["metadata_status"] != "complete":
            missing_ids.append(aid)

    for i in range(0, len(missing_ids), 50):
        chunk = missing_ids[i : i + 50]
        try:
            resp = sp.artists(chunk)
            for artist_obj in resp.get("artists", []) or []:
                if not artist_obj:
                    continue
                upsert_artist_metadata(
                    conn,
                    name=artist_obj.get("name", "Unknown Artist"),
                    spotify_id=artist_obj.get("id"),
                    image_url=_best_image_url(artist_obj.get("images")),
                    popularity=artist_obj.get("popularity"),
                    followers=(artist_obj.get("followers") or {}).get("total"),
                    genres=artist_obj.get("genres") or [],
                    metadata_status="complete",
                )
        except Exception:
            continue


def fetch_and_save(db_path: Path = DEFAULT_DB_PATH, podcast_db_path: Path = DEFAULT_PODCAST_DB_PATH) -> dict:
    added_tracks = 0
    added_podcasts = 0
    conn = get_connection(db_path)
    ensure_v2_schema(conn)

    try:
        sp = get_spotify_client(
            scope="user-read-recently-played user-read-currently-playing user-read-playback-state"
        )

        print("--- 🔍 Checking Spotify for new history ---")
        results = sp.current_user_recently_played(limit=50)
        artist_ids_to_check: set[str] = set()

        for item in results.get("items", []):
            track = item.get("track")
            episode = item.get("episode")
            played_at = item.get("played_at")
            if not played_at:
                continue

            if track and track.get("type") == "episode":
                episode = track
                track = None

            if episode:
                episode_name = episode.get("name", "Unknown Episode")
                show = episode.get("show") or {}
                show_name = show.get("name", "Unknown Podcast")
                publisher = show.get("publisher", "Unknown Publisher")
                duration_ms = episode.get("duration_ms")
                uri = episode.get("uri")
                if save_podcast_stream(
                    played_at,
                    episode_name,
                    show_name,
                    publisher,
                    duration_ms,
                    spotify_uri=uri,
                    db_path=db_path,
                    podcast_db_path=podcast_db_path,
                ):
                    added_podcasts += 1

            elif track:
                track_name = track.get("name", "Unknown")
                artists_raw = track.get("artists") or []
                all_artists = [
                    {"name": a.get("name", "Unknown Artist"), "id": a.get("id")}
                    for a in artists_raw
                    if a.get("name")
                ] or [{"name": "Unknown Artist", "id": None}]
                for a in all_artists:
                    if a.get("id"):
                        artist_ids_to_check.add(a["id"])

                primary_artist = all_artists[0]["name"]
                album = track.get("album") or {}
                album_name = album.get("name", "Unknown Album")
                album_id = album.get("id")
                album_img = _best_image_url(album.get("images"))
                album_release = album.get("release_date")
                album_total = album.get("total_tracks")
                duration_ms = track.get("duration_ms")
                track_id = track.get("id")
                spotify_uri = track.get("uri")
                popularity = track.get("popularity")
                preview_url = track.get("preview_url")

                inserted = record_listening_event(
                    conn,
                    played_at=played_at,
                    track_name=track_name,
                    primary_artist_name=primary_artist,
                    album_name=album_name,
                    track_id=track_id,
                    album_id=album_id,
                    all_artists=all_artists,
                    spotify_uri=spotify_uri,
                    actual_ms_played=None,  # recently-played API does not report actual ms listened
                    track_duration_ms=duration_ms,
                    duration_source="track_duration_api",
                    source="api_recent",
                    metadata_status="complete" if track_id else "partial",
                    album_image_url=album_img,
                    album_release_date=album_release,
                    album_total_tracks=album_total,
                    track_popularity=popularity,
                    preview_url=preview_url,
                    also_write_legacy=True,
                )
                if inserted:
                    added_tracks += 1
                    print(f"✅ Added Track: {track_name} by {primary_artist}")

        _enrich_artists_batch(conn, sp, artist_ids_to_check)

        now_utc = utc_now_iso()
        conn.execute(
            """
            INSERT INTO sync_logs (ran_at_utc, source, status, tracks_added, podcasts_added, message)
            VALUES (?, 'api_recent', 'success', ?, ?, 'Synced recently played items')
            """,
            (now_utc, added_tracks, added_podcasts),
        )
        conn.commit()

        # Update Verification Log (local readable timestamp)
        from datetime import datetime
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        Path("last_run.txt").write_text(
            f"Last successful sync: {now_str}\nNew tracks added: {added_tracks}\nNew podcasts added: {added_podcasts}",
            encoding="utf-8",
        )

        if added_tracks > 0 or added_podcasts > 0:
            print(f"\n✨ Success! Added {added_tracks} music tracks and {added_podcasts} podcasts.")
        else:
            print("\n☕ No new content found since last check.")

        return {"status": "success", "tracks_added": added_tracks, "podcasts_added": added_podcasts}

    except Exception as exc:
        conn.execute(
            """
            INSERT INTO sync_logs (ran_at_utc, source, status, tracks_added, podcasts_added, message)
            VALUES (?, 'api_recent', 'error', 0, 0, ?)
            """,
            (utc_now_iso(), str(exc)),
        )
        conn.commit()
        print(f"❌ Error: {exc}")
        return {"status": "error", "error": str(exc), "tracks_added": 0, "podcasts_added": 0}
    finally:
        conn.close()


if __name__ == "__main__":
    fetch_and_save()
