import argparse
import json
import sqlite3
from pathlib import Path
from typing import Iterable, Optional

from db import (
    DEFAULT_DB_PATH,
    ensure_v2_schema,
    get_connection,
    make_event_key,
    normalize_utc_timestamp,
    record_listening_event,
    utc_now_iso,
)


def _extract_spotify_id(uri: Optional[str], prefix: str = "spotify:track:") -> Optional[str]:
    if uri and isinstance(uri, str) and uri.startswith(prefix):
        return uri[len(prefix) :]
    return None


def _detect_format(rows: list) -> str:
    if not rows:
        return "empty"
    sample = rows[0] if isinstance(rows[0], dict) else {}
    if "ts" in sample or "master_metadata_track_name" in sample or "spotify_track_uri" in sample:
        return "extended_export"
    if "endTime" in sample or "trackName" in sample or "episodeName" in sample:
        return "basic_export"
    return "generic_json"


def import_json_payloads(
    db_path: Path,
    payloads: Iterable[tuple[str, object]],
    *,
    also_write_legacy: bool = True,
) -> dict:
    """
    Import parsed Spotify JSON payloads [(filename, data), ...] into the v2 database.
    Preserves existing records, avoids duplicates, upgrades unverified legacy durations
    when exact measured export rows arrive, and records import_jobs metadata.
    """
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    cursor = conn.cursor()

    total_inserted = 0
    total_skipped = 0
    total_invalid = 0
    total_podcasts = 0
    jobs = []

    for filename, data in payloads:
        started = utc_now_iso()
        if isinstance(data, dict):
            if "StreamingHistory" in data:
                rows = data["StreamingHistory"]
            else:
                rows = data.get("songs", [])
        elif isinstance(data, list):
            rows = data
        else:
            rows = []

        fmt = _detect_format(rows)
        inserted = 0
        skipped = 0
        invalid = 0

        for item in rows:
            if not isinstance(item, dict):
                invalid += 1
                continue

            end_time = (
                item.get("ts")
                or item.get("endTime")
                or item.get("end_time")
                or item.get("timestamp")
            )
            if not end_time:
                invalid += 1
                continue

            try:
                played_at_utc = normalize_utc_timestamp(str(end_time))
            except Exception:
                invalid += 1
                continue

            ms_played = item.get("ms_played")
            if ms_played is None:
                ms_played = item.get("msPlayed")
            try:
                ms_played_int = int(ms_played) if ms_played is not None else 0
            except (TypeError, ValueError):
                ms_played_int = 0

            # Handle podcast episodes in Extended or Basic exports
            episode_name = item.get("episode_name") or item.get("episodeName")
            if episode_name:
                show_name = item.get("episode_show_name") or item.get("podcastName") or "Unknown Podcast"
                ep_uri = item.get("spotify_episode_uri")
                ev_key = make_event_key(played_at_utc, episode_name, show_name)
                cursor.execute(
                    """
                    INSERT OR IGNORE INTO podcast_events (
                        event_key, played_at_utc, episode_name, show_name, publisher,
                        spotify_uri, actual_ms_played, episode_duration_ms, duration_source, source
                    ) VALUES (?, ?, ?, ?, 'Unknown Publisher', ?, ?, NULL, 'measured_export', ?)
                    """,
                    (ev_key, played_at_utc, episode_name, show_name, ep_uri, ms_played_int, fmt),
                )
                if cursor.rowcount:
                    inserted += 1
                    total_podcasts += 1
                else:
                    skipped += 1
                continue

            track_name = (
                item.get("master_metadata_track_name")
                or item.get("trackName")
                or item.get("track_name")
                or item.get("title")
            )
            artist_name = (
                item.get("master_metadata_album_artist_name")
                or item.get("artistName")
                or item.get("artist_name")
                or item.get("artist")
            )
            album_name = (
                item.get("master_metadata_album_album_name")
                or item.get("albumName")
                or item.get("album_name")
                or "Unknown Album"
            )

            if not track_name:
                invalid += 1
                continue

            spotify_uri = item.get("spotify_track_uri")
            track_id = _extract_spotify_id(spotify_uri, "spotify:track:")
            skipped_flag = item.get("skipped")
            platform = item.get("platform")
            conn_country = item.get("conn_country")
            shuffle_flag = item.get("shuffle")
            reason_start = item.get("reason_start")
            reason_end = item.get("reason_end")

            ok = record_listening_event(
                conn,
                played_at=played_at_utc,
                track_name=str(track_name),
                primary_artist_name=str(artist_name or "Unknown Artist"),
                album_name=str(album_name or "Unknown Album"),
                track_id=track_id,
                spotify_uri=spotify_uri,
                actual_ms_played=ms_played_int,
                track_duration_ms=None,
                duration_source="measured_export",
                source=fmt,
                metadata_status="complete" if track_id else "partial",
                skipped=bool(skipped_flag) if skipped_flag is not None else None,
                platform=platform,
                conn_country=conn_country,
                shuffle=bool(shuffle_flag) if shuffle_flag is not None else None,
                reason_start=reason_start,
                reason_end=reason_end,
                also_write_legacy=also_write_legacy,
            )
            if ok:
                inserted += 1
            else:
                skipped += 1

        finished = utc_now_iso()
        cursor.execute(
            """
            INSERT INTO import_jobs (
                started_at_utc, finished_at_utc, filename, format_detected,
                inserted_count, skipped_count, invalid_count, status, details
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'completed', ?)
            """,
            (
                started,
                finished,
                filename,
                fmt,
                inserted,
                skipped,
                invalid,
                f"Total rows inspected: {len(rows)}",
            ),
        )
        total_inserted += inserted
        total_skipped += skipped
        total_invalid += invalid
        jobs.append(
            {
                "filename": filename,
                "format": fmt,
                "inserted": inserted,
                "skipped": skipped,
                "invalid": invalid,
                "total": len(rows),
            }
        )

    conn.commit()
    conn.close()
    return {
        "inserted": total_inserted,
        "skipped": total_skipped,
        "invalid": total_invalid,
        "podcasts_inserted": total_podcasts,
        "jobs": jobs,
    }


def import_streaming_history(db_path: Path, export_paths: list) -> dict:
    payloads = []
    for p in export_paths:
        path = Path(p)
        if not path.exists():
            print(f"Skipping missing file: {path}")
            continue
        with path.open(encoding="utf-8") as f:
            payloads.append((path.name, json.load(f)))
    summary = import_json_payloads(db_path, payloads)
    print(
        f"Inserted: {summary['inserted']}, Skipped: {summary['skipped']}, Invalid: {summary['invalid']}"
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description="Import Spotify StreamingHistory JSON into spotify_wrapped.db")
    parser.add_argument("export_dir", help="Folder containing StreamingHistory JSON files")
    parser.add_argument("--db", default=str(DEFAULT_DB_PATH), help="Path to sqlite DB")
    args = parser.parse_args()

    export_dir = Path(args.export_dir)
    if not export_dir.exists():
        print("Export folder not found:", export_dir)
        return

    files = sorted(export_dir.glob("*.json"))
    if not files:
        print("No JSON files found in", export_dir)
        return

    import_streaming_history(Path(args.db), [str(p) for p in files])


if __name__ == "__main__":
    main()
