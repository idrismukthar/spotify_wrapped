import csv
import io
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from analytics import (
    build_time_window,
    compute_full_analytics,
    get_diary_calendar,
    get_diary_day,
    get_entity_detail,
    get_hour_breakdown,
)
from db import (
    BASE_DIR,
    DEFAULT_DB_PATH,
    DEFAULT_PODCAST_DB_PATH,
    UPLOADS_DIR,
    ensure_v2_schema,
    get_connection,
    migrate_legacy_database,
)
from enrich_metadata import enrich_top_entities
from fetch_data import fetch_and_save
from import_spotify_export import import_json_payloads

app = FastAPI(title="My Wrapped — Personal Music Intelligence Platform")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://127.0.0.1:8000",
        "http://localhost:8000",
    ],
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")

APP_STATE: dict[str, Path] = {
    "db_path": DEFAULT_DB_PATH,
}


def get_active_db_path() -> Path:
    path = APP_STATE["db_path"]
    if not path.exists():
        APP_STATE["db_path"] = DEFAULT_DB_PATH
    return APP_STATE["db_path"]


@app.on_event("startup")
def _startup_ensure_schema():
    if DEFAULT_DB_PATH.exists():
        migrate_legacy_database(DEFAULT_DB_PATH, create_backup=True)


@app.get("/")
def homepage():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/meta")
def api_meta():
    db_path = get_active_db_path()
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    total_events = conn.execute("SELECT COUNT(*) FROM listening_events").fetchone()[0]
    artists_with_img = conn.execute(
        "SELECT COUNT(*) FROM artists WHERE image_url IS NOT NULL AND image_url != ''"
    ).fetchone()[0]
    total_artists = conn.execute("SELECT COUNT(*) FROM artists").fetchone()[0]
    albums_with_img = conn.execute(
        "SELECT COUNT(*) FROM albums WHERE image_url IS NOT NULL AND image_url != ''"
    ).fetchone()[0]
    total_albums = conn.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
    tracks_with_preview = conn.execute(
        "SELECT COUNT(*) FROM tracks WHERE preview_url IS NOT NULL AND preview_url != ''"
    ).fetchone()[0]
    years = [
        int(r[0])
        for r in conn.execute(
            "SELECT DISTINCT substr(played_at_utc, 1, 4) AS yr FROM listening_events WHERE length(played_at_utc) >= 4 ORDER BY yr DESC"
        ).fetchall()
        if r[0] and r[0].isdigit()
    ]
    sync_logs = [
        dict(r)
        for r in conn.execute(
            "SELECT ran_at_utc, source, status, tracks_added, podcasts_added, message FROM sync_logs ORDER BY id DESC LIMIT 10"
        ).fetchall()
    ]
    import_jobs = [
        dict(r)
        for r in conn.execute(
            "SELECT started_at_utc, filename, format_detected, inserted_count, skipped_count, invalid_count, status FROM import_jobs ORDER BY id DESC LIMIT 10"
        ).fetchall()
    ]
    conn.close()

    return {
        "active_db": db_path.name,
        "is_default_db": db_path.resolve() == DEFAULT_DB_PATH.resolve(),
        "total_events": total_events,
        "available_years": years,
        "metadata_coverage": {
            "artists_with_images": artists_with_img,
            "total_artists": total_artists,
            "albums_with_images": albums_with_img,
            "total_albums": total_albums,
            "tracks_with_previews": tracks_with_preview,
        },
        "sync_logs": sync_logs,
        "import_jobs": import_jobs,
    }


@app.get("/api/analytics")
@app.get("/api/wrapped")
def api_analytics(
    range: str = Query("wrapped_2026", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
    top_limit: int = Query(20, ge=5, le=100),
):
    return compute_full_analytics(
        get_active_db_path(),
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
        top_limit=top_limit,
    )


@app.get("/api/stats")
def api_stats(
    range: str = Query("all", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    """Backward-compatible stats endpoint backed by the verified analytics engine."""
    data = compute_full_analytics(
        get_active_db_path(),
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
        top_limit=20,
    )
    ov = data["overview"]
    return {
        "total_listening_time_ms": ov["measured_listening_ms"] if ov["measured_events_count"] > 0 else ov["estimated_track_duration_ms"],
        "measured_listening_ms": ov["measured_listening_ms"],
        "estimated_track_duration_ms": ov["estimated_track_duration_ms"],
        "measured_coverage_pct": ov["measured_coverage_pct"],
        "duration_note": ov["duration_note"],
        "total_tracks": ov["total_plays"],
        "unique_artists": ov["unique_artists"],
        "unique_tracks": ov["unique_tracks"],
        "top_artists": data["artists"]["top"][:10],
        "top_tracks": data["tracks"]["top"][:10],
        "top_genres": data["genres"]["top"][:10],
        "range": range,
        "year": year,
        "month": month,
    }


@app.get("/api/habits")
def api_habits(
    range: str = Query("all", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    data = compute_full_analytics(
        get_active_db_path(),
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
        top_limit=20,
    )
    h = data["habits"]
    return {
        "hours": h["hours"],
        "weekday": h["weekdays"],
        "hour_details": h["hour_details"],
        "time_of_day": h["time_of_day"],
        "time_of_day_pct": h["time_of_day_pct"],
        "seasons": h["seasons"],
        "most_active_hour": h["most_active_hour"],
        "least_active_hour": h["least_active_hour"],
        "most_active_weekday": h["most_active_weekday"],
        "most_active_day": h["most_active_day"],
        "longest_streak": h["longest_streak"],
        "longest_gap": h["longest_gap"],
    }


@app.get("/api/habits/hour/{hour}")
def api_habit_hour(
    hour: int,
    range: str = Query("all", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    if not (0 <= hour <= 23):
        raise HTTPException(status_code=400, detail="Hour must be between 0 and 23")
    return get_hour_breakdown(
        get_active_db_path(),
        hour,
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
    )


@app.get("/api/diary")
def api_diary_calendar(month: Optional[str] = None, tz_offset: int = Query(60, ge=-720, le=840)):
    try:
        return get_diary_calendar(get_active_db_path(), month_str=month, tz_offset_minutes=tz_offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/diary/{date_str}")
def api_diary_day(date_str: str, tz_offset: int = Query(60, ge=-720, le=840)):
    try:
        return get_diary_day(get_active_db_path(), date_str=date_str, tz_offset_minutes=tz_offset)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/entity/{kind}")
def api_entity_detail(
    kind: str,
    q: str = Query(..., min_length=1),
    tz_offset: int = Query(60, ge=-720, le=840),
):
    if kind not in ("artist", "album", "track"):
        raise HTTPException(status_code=400, detail="Invalid entity kind")
    return get_entity_detail(get_active_db_path(), kind=kind, query=q, tz_offset_minutes=tz_offset)


@app.get("/api/podcasts")
def api_podcasts(
    range: str = Query("all", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    db_path = get_active_db_path()
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    window = build_time_window(
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
    )
    clauses = []
    params = []
    if window.start_utc:
        clauses.append("played_at_utc >= ?")
        params.append(window.start_utc.isoformat().replace("+00:00", "Z"))
    if window.end_utc:
        clauses.append("played_at_utc < ?")
        params.append(window.end_utc.isoformat().replace("+00:00", "Z"))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    rows = conn.execute(
        f"SELECT played_at_utc, episode_name, show_name, publisher, actual_ms_played, episode_duration_ms FROM podcast_events {where_sql} ORDER BY played_at_utc DESC",
        params,
    ).fetchall()
    conn.close()

    total_ms = 0
    show_counts: dict[str, int] = {}
    ep_counts: dict[tuple[str, str], int] = {}
    pub_counts: dict[str, int] = {}
    for r in rows:
        ms = r["actual_ms_played"] if r["actual_ms_played"] is not None else (r["episode_duration_ms"] or 0)
        total_ms += ms
        sh = r["show_name"] or "Unknown Podcast"
        ep = r["episode_name"] or "Unknown Episode"
        pub = r["publisher"] or "Unknown Publisher"
        show_counts[sh] = show_counts.get(sh, 0) + 1
        ep_counts[(ep, sh)] = ep_counts.get((ep, sh), 0) + 1
        pub_counts[pub] = pub_counts.get(pub, 0) + 1

    return {
        "total_podcast_hours": round(total_ms / 3600000.0, 2),
        "episodes_listened": len(rows),
        "unique_shows": len(show_counts),
        "top_shows": [{"show": k, "plays": v} for k, v in sorted(show_counts.items(), key=lambda x: x[1], reverse=True)[:10]],
        "top_episodes": [{"episode": k[0], "show": k[1], "plays": v} for k, v in sorted(ep_counts.items(), key=lambda x: x[1], reverse=True)[:10]],
        "top_publishers": [{"publisher": k, "plays": v} for k, v in sorted(pub_counts.items(), key=lambda x: x[1], reverse=True)[:10]],
    }


@app.get("/api/search")
def api_search(q: str = Query(..., min_length=1)):
    query = f"%{q.lower()}%"
    conn = get_connection(get_active_db_path())
    ensure_v2_schema(conn)
    music_rows = conn.execute(
        """
        SELECT e.played_at_utc, e.track_name, e.primary_artist_name, e.album_name,
               al.image_url AS album_image_url, t.preview_url, COALESCE(e.track_id, t.spotify_id) AS spotify_id
        FROM listening_events e
        LEFT JOIN albums al ON e.album_key = al.album_key
        LEFT JOIN tracks t ON e.track_key = t.track_key
        WHERE lower(e.track_name) LIKE ? OR lower(e.primary_artist_name) LIKE ? OR lower(e.album_name) LIKE ?
        ORDER BY e.played_at_utc DESC
        LIMIT 50
        """,
        (query, query, query),
    ).fetchall()
    podcast_rows = conn.execute(
        """
        SELECT played_at_utc, episode_name, show_name, publisher
        FROM podcast_events
        WHERE lower(episode_name) LIKE ? OR lower(show_name) LIKE ? OR lower(publisher) LIKE ?
        ORDER BY played_at_utc DESC
        LIMIT 50
        """,
        (query, query, query),
    ).fetchall()
    conn.close()

    return {
        "music": [
            {
                "played_at": r["played_at_utc"],
                "track": r["track_name"],
                "artist": r["primary_artist_name"],
                "album": r["album_name"],
                "album_image_url": r["album_image_url"],
                "preview_url": r["preview_url"],
                "spotify_id": r["spotify_id"],
            }
            for r in music_rows
        ],
        "podcasts": [
            {
                "played_at": r["played_at_utc"],
                "episode": r["episode_name"],
                "show": r["show_name"],
                "publisher": r["publisher"],
            }
            for r in podcast_rows
        ],
    }


@app.post("/api/upload-db")
async def api_upload_db(request: Request, filename: str = Query("uploaded_spotify_wrapped.db")):
    """Upload a SQLite .db file, validate and migrate an isolated copy under uploads/, and activate it."""
    raw = await request.body()
    if not raw or len(raw) < 16 or raw[:16] != b"SQLite format 3\x00":
        raise HTTPException(status_code=400, detail="Invalid SQLite database file.")
    if len(raw) > 250 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Database file exceeds 250 MB limit.")

    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = Path(filename).name
    if not safe_name.endswith(".db"):
        safe_name += ".db"
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    dest = UPLOADS_DIR / f"{stamp}_{safe_name}"
    dest.write_bytes(raw)

    try:
        test_conn = sqlite3.connect(str(dest))
        tables = {r[0] for r in test_conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        test_conn.close()
        if "streams" not in tables and "listening_events" not in tables:
            dest.unlink(missing_ok=True)
            raise HTTPException(
                status_code=400,
                detail="SQLite file must contain a 'streams' or 'listening_events' table.",
            )
        summary = migrate_legacy_database(dest, create_backup=False)
        APP_STATE["db_path"] = dest
        return {
            "status": "activated",
            "active_db": dest.name,
            "migration": summary,
        }
    except HTTPException:
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail=f"Failed to read uploaded database: {exc}")


@app.post("/api/reset-db")
def api_reset_db():
    APP_STATE["db_path"] = DEFAULT_DB_PATH
    return {"status": "reset", "active_db": DEFAULT_DB_PATH.name}


@app.post("/api/import-json")
async def api_import_json(request: Request, filename: str = Query("StreamingHistory.json")):
    raw = await request.body()
    if not raw:
        raise HTTPException(status_code=400, detail="Empty file body.")
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}")

    safe_name = Path(filename).name
    summary = import_json_payloads(get_active_db_path(), [(safe_name, parsed)])
    return summary


@app.post("/api/enrich")
def api_enrich(
    start_date: Optional[str] = Query("2025-12-26"),
    artist_limit: int = Query(30, ge=5, le=100),
    album_limit: int = Query(30, ge=5, le=100),
    track_limit: int = Query(25, ge=5, le=60),
    include_previews: bool = Query(True),
):
    return enrich_top_entities(
        get_active_db_path(),
        artist_limit=artist_limit,
        album_limit=album_limit,
        track_limit=track_limit,
        start_date=start_date,
        include_spotify=True,
        include_previews=include_previews,
    )


@app.post("/api/sync")
def api_sync():
    return fetch_and_save(db_path=get_active_db_path(), podcast_db_path=DEFAULT_PODCAST_DB_PATH)


@app.get("/api/export/csv")
def api_export_csv(
    range: str = Query("wrapped_2026", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    db_path = get_active_db_path()
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    window = build_time_window(
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
    )
    clauses = []
    params = []
    if window.start_utc:
        clauses.append("played_at_utc >= ?")
        params.append(window.start_utc.isoformat().replace("+00:00", "Z"))
    if window.end_utc:
        clauses.append("played_at_utc < ?")
        params.append(window.end_utc.isoformat().replace("+00:00", "Z"))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT played_at_utc, track_name, primary_artist_name, album_name,
               actual_ms_played, track_duration_ms, duration_source, source, spotify_uri
        FROM listening_events
        {where_sql}
        ORDER BY played_at_utc DESC
        """,
        params,
    ).fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "played_at_utc",
        "track_name",
        "artist_name",
        "album_name",
        "actual_ms_played",
        "track_duration_ms",
        "duration_source",
        "source",
        "spotify_uri",
    ])
    for r in rows:
        writer.writerow(list(r))
    buf.seek(0)
    return StreamingResponse(
        iter([buf.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="my_wrapped_{range}.csv"'},
    )


@app.get("/api/export/summary")
def api_export_summary(
    range: str = Query("wrapped_2026", pattern="^(all|30d|7d|today|wrapped_2026)$"),
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset: int = Query(60, ge=-720, le=840),
):
    payload = compute_full_analytics(
        get_active_db_path(),
        range_name=range,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset,
        top_limit=20,
    )
    return JSONResponse(
        content=payload,
        headers={"Content-Disposition": f'attachment; filename="my_wrapped_summary_{range}.json"'},
    )


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app:app", host="127.0.0.1", port=8000)
