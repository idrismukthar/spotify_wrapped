import math
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from db import DEFAULT_DB_PATH, ensure_v2_schema, get_connection, parse_utc_datetime


@dataclass
class TimeWindow:
    start_utc: Optional[datetime]
    end_utc: Optional[datetime]
    tz_offset_minutes: int
    label: str


def build_time_window(
    *,
    range_name: str = "all",
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset_minutes: int = 60,
    now_utc: Optional[datetime] = None,
) -> TimeWindow:
    """Build a timezone-aware UTC [start_utc, end_utc) window from user filters."""
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    now = (now_utc or datetime.now(timezone.utc)).astimezone(tz)

    if start_date or end_date:
        s_utc = None
        e_utc = None
        if start_date:
            sd = date.fromisoformat(start_date[:10])
            s_utc = datetime(sd.year, sd.month, sd.day, tzinfo=tz).astimezone(timezone.utc)
        if end_date:
            ed = date.fromisoformat(end_date[:10])
            e_utc = datetime(ed.year, ed.month, ed.day, tzinfo=tz).astimezone(timezone.utc) + timedelta(days=1)
        label = f"{start_date or '...'} to {end_date or 'Now'}"
        return TimeWindow(s_utc, e_utc, tz_offset_minutes, label)

    if year and month:
        s_local = datetime(year, month, 1, tzinfo=tz)
        e_local = datetime(year + 1, 1, 1, tzinfo=tz) if month == 12 else datetime(year, month + 1, 1, tzinfo=tz)
        return TimeWindow(
            s_local.astimezone(timezone.utc),
            e_local.astimezone(timezone.utc),
            tz_offset_minutes,
            f"{year}-{month:02d}",
        )

    if year:
        s_local = datetime(year, 1, 1, tzinfo=tz)
        e_local = datetime(year + 1, 1, 1, tzinfo=tz)
        return TimeWindow(
            s_local.astimezone(timezone.utc),
            e_local.astimezone(timezone.utc),
            tz_offset_minutes,
            str(year),
        )

    if range_name == "today":
        s_local = datetime(now.year, now.month, now.day, tzinfo=tz)
        e_local = s_local + timedelta(days=1)
        return TimeWindow(s_local.astimezone(timezone.utc), e_local.astimezone(timezone.utc), tz_offset_minutes, "Today")
    if range_name == "7d":
        return TimeWindow((now - timedelta(days=7)).astimezone(timezone.utc), now.astimezone(timezone.utc), tz_offset_minutes, "Last 7 Days")
    if range_name == "30d":
        return TimeWindow((now - timedelta(days=30)).astimezone(timezone.utc), now.astimezone(timezone.utc), tz_offset_minutes, "Last 30 Days")
    if range_name == "wrapped_2026":
        s_local = datetime(2025, 12, 26, tzinfo=tz)
        return TimeWindow(s_local.astimezone(timezone.utc), None, tz_offset_minutes, "Since 2025-12-26")

    return TimeWindow(None, None, tz_offset_minutes, "All Time")


def _to_iso_z(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _load_events(conn: sqlite3.Connection, window: TimeWindow) -> list[dict[str, Any]]:
    """Fetch enriched listening_events inside the UTC window along with joined artist/album/track metadata."""
    clauses = []
    params: list[Any] = []
    if window.start_utc is not None:
        clauses.append("e.played_at_utc >= ?")
        params.append(_to_iso_z(window.start_utc))
    if window.end_utc is not None:
        clauses.append("e.played_at_utc < ?")
        params.append(_to_iso_z(window.end_utc))
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""

    sql = f"""
        SELECT
            e.event_key,
            e.played_at_utc,
            e.track_key,
            e.track_id,
            e.track_name,
            e.primary_artist_name,
            e.album_key,
            e.album_id,
            e.album_name,
            e.spotify_uri,
            e.actual_ms_played,
            e.track_duration_ms,
            e.duration_source,
            e.source,
            e.skipped
        FROM listening_events e
        {where_sql}
        ORDER BY e.played_at_utc ASC
    """
    rows = conn.execute(sql, params).fetchall()

    # Load lookup maps in memory for O(1) joins (avoids slow SQLite expression joins)
    artist_map = {
        (r["name"] or "").strip().lower(): (r["image_url"], r["genres"], r["spotify_id"])
        for r in conn.execute("SELECT name, image_url, genres, spotify_id FROM artists").fetchall()
    }
    album_map = {
        r["album_key"]: (r["image_url"], r["release_date"], r["total_tracks"], r["spotify_id"])
        for r in conn.execute("SELECT album_key, image_url, release_date, total_tracks, spotify_id FROM albums").fetchall()
    }
    track_map = {
        r["track_key"]: (r["spotify_id"], r["preview_url"], r["popularity"], r["duration_ms"])
        for r in conn.execute("SELECT track_key, spotify_id, preview_url, popularity, duration_ms FROM tracks").fetchall()
    }

    tz = timezone(timedelta(minutes=window.tz_offset_minutes))
    events: list[dict[str, Any]] = []
    for r in rows:
        dt_utc = parse_utc_datetime(r["played_at_utc"])
        dt_local = dt_utc.astimezone(tz)
        dur_src = r["duration_source"] or "unknown"
        measured_ms = r["actual_ms_played"] if dur_src == "measured_export" and r["actual_ms_played"] is not None else None
        a_img, raw_genres_str, _ = artist_map.get((r["primary_artist_name"] or "").strip().lower(), (None, "", None))
        al_img, al_rel, al_tot, _ = album_map.get(r["album_key"], (None, None, None, None))
        t_sp_id, t_prev, t_pop, t_meta_dur = track_map.get(r["track_key"], (None, None, None, None))
        est_ms = measured_ms if measured_ms is not None else (r["track_duration_ms"] or t_meta_dur or 0)
        raw_genres = raw_genres_str or ""
        genres = [g.strip().lower() for g in raw_genres.split(",") if g.strip() and g.strip().lower() not in ("unknown", "not_found")]

        events.append({
            "event_key": r["event_key"],
            "played_at_utc": r["played_at_utc"],
            "dt_local": dt_local,
            "date_str": dt_local.strftime("%Y-%m-%d"),
            "month_str": dt_local.strftime("%Y-%m"),
            "week_str": dt_local.strftime("%Y-W%W"),
            "hour": dt_local.hour,
            "weekday": dt_local.strftime("%A"),
            "track_key": r["track_key"],
            "track_name": r["track_name"],
            "artist_name": r["primary_artist_name"],
            "album_key": r["album_key"],
            "album_name": r["album_name"] or "Unknown Album",
            "measured_ms": measured_ms,
            "estimated_ms": est_ms,
            "duration_source": dur_src,
            "source": r["source"],
            "artist_image_url": a_img,
            "album_image_url": al_img,
            "album_release_date": al_rel,
            "album_total_tracks": al_tot,
            "track_spotify_id": r["track_id"] or t_sp_id,
            "spotify_uri": r["spotify_uri"],
            "preview_url": t_prev,
            "popularity": t_pop,
            "genres": genres,
        })
    return events


def _load_prior_archive_sets(conn: sqlite3.Connection, start_utc: Optional[datetime]) -> tuple[set[str], set[str]]:
    """Return artists and tracks seen strictly BEFORE the active window start for discovery calculations."""
    if start_utc is None:
        return set(), set()
    iso = _to_iso_z(start_utc)
    prior_artists = set(
        r[0].strip().lower()
        for r in conn.execute(
            "SELECT DISTINCT primary_artist_name FROM listening_events WHERE played_at_utc < ?", (iso,)
        ).fetchall()
        if r[0]
    )
    prior_tracks = set(
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT track_key FROM listening_events WHERE played_at_utc < ? AND track_key IS NOT NULL", (iso,)
        ).fetchall()
    )
    return prior_artists, prior_tracks


def _compute_shannon_diversity(counts: Counter) -> tuple[float, float]:
    total = sum(counts.values())
    if total <= 0 or len(counts) == 0:
        return 0.0, 0.0
    h = 0.0
    for c in counts.values():
        if c > 0:
            p = c / total
            h -= p * math.log(p)
    evenness = (h / math.log(len(counts))) if len(counts) > 1 else 0.0
    return round(h, 3), round(evenness, 3)


def _compute_streaks_and_gaps(sorted_dates: list[date]) -> tuple[dict, dict]:
    if not sorted_dates:
        return {"days": 0, "start": None, "end": None}, {"days": 0, "start": None, "end": None}
    unique_days = sorted(set(sorted_dates))
    best_streak = (1, unique_days[0], unique_days[0])
    cur_len = 1
    cur_start = unique_days[0]
    best_gap = (0, None, None)

    for prev, curr in zip(unique_days, unique_days[1:]):
        diff = (curr - prev).days
        if diff == 1:
            cur_len += 1
            if cur_len > best_streak[0]:
                best_streak = (cur_len, cur_start, curr)
        else:
            cur_len = 1
            cur_start = curr
            gap_days = diff - 1
            if gap_days > best_gap[0]:
                best_gap = (gap_days, prev.isoformat(), curr.isoformat())

    return (
        {"days": best_streak[0], "start": best_streak[1].isoformat(), "end": best_streak[2].isoformat()},
        {"days": best_gap[0], "start": best_gap[1], "end": best_gap[2]},
    )


def _season_for_month(month: int) -> str:
    if month in (12, 1, 2):
        return "Winter"
    if month in (3, 4, 5):
        return "Spring"
    if month in (6, 7, 8):
        return "Summer"
    return "Autumn"


def _compute_personalities(metrics: dict[str, Any]) -> dict[str, Any]:
    """Rule-based, transparent musical personality scoring with supporting evidence."""
    total_plays = metrics["overview"]["total_plays"]
    if total_plays == 0:
        return {
            "primary": {
                "id": "silent",
                "title": "Waiting for Your First Note",
                "description": "No listening events recorded in this period yet.",
                "evidence": [],
                "confidence": "none",
            },
            "secondary": None,
            "all_scores": [],
        }

    unique_artists = metrics["overview"]["unique_artists"]
    unique_tracks = metrics["overview"]["unique_tracks"]
    repeat_ratio = round(total_plays / max(unique_tracks, 1), 2)
    top5_share = metrics["behaviour"]["top5_artist_concentration_pct"]
    night_pct = metrics["habits"]["time_of_day_pct"].get("Night", 0.0)
    shannon = metrics["genres"]["shannon_diversity_index"]
    evenness = metrics["genres"]["normalized_evenness"]
    new_artist_ratio = metrics["discovery"]["new_to_library_artist_share_pct"]
    avg_tracks_per_album = metrics["behaviour"]["avg_tracks_per_album"]
    nostalgic_share = metrics["behaviour"]["pre_2020_release_share_pct"]
    returning_artists_count = metrics["discovery"]["returning_artists_count"]

    candidates = [
        {
            "id": "loyalist",
            "title": "The Loyalist",
            "score": round(min(100.0, top5_share * 1.45), 1),
            "description": "You build deep, long-term bonds with a core circle of favourite artists and keep coming back to them.",
            "evidence": [
                f"Top 5 artists account for {top5_share}% of your plays",
                f"Top artist: {metrics['artists']['top'][0]['artist']} ({metrics['artists']['top'][0]['plays']} plays)" if metrics["artists"]["top"] else "",
            ],
        },
        {
            "id": "repeater",
            "title": "The Repeater",
            "score": round(min(100.0, (repeat_ratio - 1.0) * 28.0), 1),
            "description": "When a track hits right, you lock it on repeat instead of skipping past it.",
            "evidence": [
                f"Average {repeat_ratio} plays per unique track",
                f"Top track replayed {metrics['tracks']['top'][0]['plays']} times" if metrics["tracks"]["top"] else "",
            ],
        },
        {
            "id": "explorer",
            "title": "The Explorer",
            "score": round(min(100.0, new_artist_ratio * 1.8 + (unique_artists / max(total_plays, 1)) * 120.0), 1),
            "description": "You constantly seek out fresh voices and expand your personal archive with new-to-library artists.",
            "evidence": [
                f"{unique_artists} unique artists across {total_plays} plays",
                f"{metrics['discovery']['new_to_library_artists_count']} new-to-archive artists ({new_artist_ratio}% of unique artists)",
            ],
        },
        {
            "id": "eclectic",
            "title": "The Eclectic Listener",
            "score": round(min(100.0, shannon * 24.0 + evenness * 25.0), 1),
            "description": "Your taste refuses to sit in one box—you fluidly cross genres with high stylistic diversity.",
            "evidence": [
                f"Shannon genre diversity index: {shannon} (evenness {evenness})",
                f"{metrics['genres']['unique_genres']} distinct genres tracked",
            ],
        },
        {
            "id": "night_owl",
            "title": "The Night Owl",
            "score": round(min(100.0, night_pct * 2.2), 1),
            "description": "Your soundtrack comes alive after dark between 22:00 and 04:59.",
            "evidence": [
                f"{night_pct}% of your listening happens at night (22:00–04:59)",
                f"Peak hour: {metrics['habits']['most_active_hour_label']}",
            ],
        },
        {
            "id": "deep_diver",
            "title": "The Deep Diver",
            "score": round(min(100.0, (avg_tracks_per_album - 1.0) * 45.0), 1),
            "description": "You don't just skim singles—you dive deep into full album tracklists.",
            "evidence": [
                f"Average {avg_tracks_per_album} distinct tracks explored per album",
                f"{metrics['overview']['unique_albums']} unique albums explored",
            ],
        },
        {
            "id": "nostalgic",
            "title": "The Nostalgic Soul",
            "score": round(min(100.0, nostalgic_share * 1.4 + min(returning_artists_count, 40) * 0.8), 1),
            "description": "You carry older classics and returning favourites through the year alongside new music.",
            "evidence": [
                f"{returning_artists_count} returning artists revisited after 30+ day breaks",
                f"{nostalgic_share}% of dated plays are from releases prior to 2020" if nostalgic_share > 0 else "Strong pattern of returning to familiar archive artists",
            ],
        },
    ]

    for c in candidates:
        c["evidence"] = [e for e in c["evidence"] if e]

    ranked = sorted(candidates, key=lambda x: x["score"], reverse=True)
    confidence = "high" if total_plays >= 500 else ("medium" if total_plays >= 50 else "emerging")
    return {
        "primary": {**ranked[0], "confidence": confidence},
        "secondary": {**ranked[1], "confidence": confidence} if len(ranked) > 1 else None,
        "all_scores": ranked,
    }


def compute_full_analytics(
    db_path: Path = DEFAULT_DB_PATH,
    *,
    range_name: str = "all",
    year: Optional[int] = None,
    month: Optional[int] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    tz_offset_minutes: int = 60,
    top_limit: int = 20,
) -> dict[str, Any]:
    """Compute the full, verified analytics payload used by both My Wrapped and Music Universe."""
    conn = get_connection(db_path)
    ensure_v2_schema(conn)

    # Available years in archive (year-independent)
    avail_years = [
        int(r[0])
        for r in conn.execute(
            "SELECT DISTINCT substr(played_at_utc, 1, 4) AS yr FROM listening_events WHERE length(played_at_utc) >= 4 ORDER BY yr DESC"
        ).fetchall()
        if r[0] and r[0].isdigit()
    ]

    window = build_time_window(
        range_name=range_name,
        year=year,
        month=month,
        start_date=start_date,
        end_date=end_date,
        tz_offset_minutes=tz_offset_minutes,
    )
    events = _load_events(conn, window)
    prior_artists, prior_tracks = _load_prior_archive_sets(conn, window.start_utc)

    # First track of 2026 in archive (useful even when viewing wrapped_2026 or all)
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    yr_2026_start = _to_iso_z(datetime(2026, 1, 1, tzinfo=tz))
    yr_2026_end = _to_iso_z(datetime(2027, 1, 1, tzinfo=tz))
    first_2026_row = conn.execute(
        """
        SELECT e.played_at_utc, e.track_name, e.primary_artist_name, e.album_name,
               al.image_url AS album_image_url, a.image_url AS artist_image_url,
               t.preview_url AS preview_url, COALESCE(e.track_id, t.spotify_id) AS track_id
        FROM listening_events e
        LEFT JOIN artists a ON lower(e.primary_artist_name) = lower(a.name)
        LEFT JOIN albums al ON e.album_key = al.album_key
        LEFT JOIN tracks t ON e.track_key = t.track_key
        WHERE e.played_at_utc >= ? AND e.played_at_utc < ?
        ORDER BY e.played_at_utc ASC
        LIMIT 1
        """,
        (yr_2026_start, yr_2026_end),
    ).fetchone()
    conn.close()

    first_2026 = None
    if first_2026_row:
        f_dt = parse_utc_datetime(first_2026_row["played_at_utc"]).astimezone(tz)
        first_2026 = {
            "played_at_utc": first_2026_row["played_at_utc"],
            "played_at_local": f_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "track": first_2026_row["track_name"],
            "artist": first_2026_row["primary_artist_name"],
            "album": first_2026_row["album_name"],
            "album_image_url": first_2026_row["album_image_url"],
            "artist_image_url": first_2026_row["artist_image_url"],
            "preview_url": first_2026_row["preview_url"],
            "spotify_id": first_2026_row["track_id"],
        }

    total_plays = len(events)
    if total_plays == 0:
        empty_payload = {
            "window": {
                "label": window.label,
                "range": range_name,
                "year": year,
                "month": month,
                "start_date": start_date,
                "end_date": end_date,
                "tz_offset_minutes": tz_offset_minutes,
                "available_years": avail_years,
            },
            "overview": {
                "total_plays": 0,
                "unique_tracks": 0,
                "unique_artists": 0,
                "unique_albums": 0,
                "active_days": 0,
                "avg_plays_per_day": 0.0,
                "avg_plays_per_active_day": 0.0,
                "measured_listening_ms": 0,
                "measured_listening_hours": None,
                "measured_events_count": 0,
                "measured_coverage_pct": 0.0,
                "estimated_track_duration_ms": 0,
                "estimated_track_duration_hours": 0.0,
                "duration_note": "No listening records found in this window.",
                "first_play": None,
                "first_play_2026": first_2026,
                "latest_play": None,
            },
            "artists": {"top": [], "total_unique": 0, "insights": {}},
            "tracks": {"top": [], "total_unique": 0, "insights": {}},
            "albums": {"top": [], "total_unique": 0, "insights": {}},
            "genres": {"top": [], "unique_genres": 0, "shannon_diversity_index": 0.0, "normalized_evenness": 0.0, "metadata_coverage_pct": 0.0, "emerging": [], "declining": []},
            "habits": {
                "hours": {f"{h:02d}": 0 for h in range(24)},
                "hour_details": {},
                "weekdays": {d: 0 for d in ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]},
                "time_of_day": {"Morning": 0, "Afternoon": 0, "Evening": 0, "Night": 0},
                "time_of_day_pct": {"Morning": 0.0, "Afternoon": 0.0, "Evening": 0.0, "Night": 0.0},
                "seasons": {},
                "most_active_hour": None,
                "most_active_hour_label": "—",
                "least_active_hour": None,
                "most_active_weekday": None,
                "least_active_weekday": None,
                "most_active_month": None,
                "most_active_day": None,
                "busiest_week": None,
                "longest_streak": {"days": 0, "start": None, "end": None},
                "longest_gap": {"days": 0, "start": None, "end": None},
            },
            "evolution": {"months": [], "narratives": [], "biggest_shift": None, "most_diverse_month": None, "most_repetitive_month": None, "discovery_month": None},
            "discovery": {"new_to_library_artists_count": 0, "new_to_library_artist_share_pct": 0.0, "new_to_library_tracks_count": 0, "returning_artists_count": 0, "new_artists_sample": [], "returning_artists_sample": []},
            "behaviour": {"repeat_listening_ratio": 0.0, "top5_artist_concentration_pct": 0.0, "avg_tracks_per_album": 0.0, "pre_2020_release_share_pct": 0.0},
            "discoveries": {},
        }
        empty_payload["personality"] = _compute_personalities(empty_payload)
        return empty_payload

    # Aggregators
    measured_ms_total = 0
    measured_events_count = 0
    estimated_ms_total = 0
    dated_releases_count = 0
    pre_2020_count = 0
    genre_tagged_plays = 0

    artist_stats: dict[str, dict[str, Any]] = {}
    track_stats: dict[str, dict[str, Any]] = {}
    album_stats: dict[str, dict[str, Any]] = {}
    genre_counts: Counter = Counter()

    hour_counts: Counter = Counter()
    hour_artists: dict[int, Counter] = defaultdict(Counter)
    hour_tracks: dict[int, Counter] = defaultdict(Counter)
    weekday_counts: Counter = Counter()
    day_counts: Counter = Counter()
    week_counts: Counter = Counter()
    month_buckets: dict[str, dict[str, Any]] = {}
    season_counts: Counter = Counter()
    tod_counts: Counter = Counter()
    local_dates: list[date] = []

    for ev in events:
        dt_l = ev["dt_local"]
        d_str = ev["date_str"]
        m_str = ev["month_str"]
        w_str = ev["week_str"]
        hr = ev["hour"]
        wd = ev["weekday"]
        local_dates.append(dt_l.date())

        if ev["measured_ms"] is not None:
            measured_ms_total += ev["measured_ms"]
            measured_events_count += 1
        estimated_ms_total += ev["estimated_ms"]

        rel = ev["album_release_date"]
        if rel and len(rel) >= 4 and rel[:4].isdigit():
            dated_releases_count += 1
            if int(rel[:4]) < 2020:
                pre_2020_count += 1

        # Time buckets
        hour_counts[hr] += 1
        hour_artists[hr][ev["artist_name"]] += 1
        hour_tracks[hr][f"{ev['track_name']} — {ev['artist_name']}"] += 1
        weekday_counts[wd] += 1
        day_counts[d_str] += 1
        week_counts[w_str] += 1
        season_counts[_season_for_month(dt_l.month)] += 1

        if 5 <= hr <= 11:
            tod_counts["Morning"] += 1
        elif 12 <= hr <= 16:
            tod_counts["Afternoon"] += 1
        elif 17 <= hr <= 21:
            tod_counts["Evening"] += 1
        else:
            tod_counts["Night"] += 1

        # Monthly bucket
        mb = month_buckets.setdefault(m_str, {
            "month": m_str,
            "plays": 0,
            "measured_ms": 0,
            "estimated_ms": 0,
            "artists": Counter(),
            "tracks": Counter(),
            "albums": Counter(),
            "genres": Counter(),
            "days": set(),
        })
        mb["plays"] += 1
        if ev["measured_ms"] is not None:
            mb["measured_ms"] += ev["measured_ms"]
        mb["estimated_ms"] += ev["estimated_ms"]
        mb["artists"][ev["artist_name"]] += 1
        mb["tracks"][ev["track_key"]] += 1
        mb["albums"][ev["album_key"]] += 1
        mb["days"].add(d_str)

        # Genres
        if ev["genres"]:
            genre_tagged_plays += 1
            for g in ev["genres"]:
                genre_counts[g] += 1
                mb["genres"][g] += 1

        # Artist aggregation
        a_key = ev["artist_name"].strip().lower()
        ast = artist_stats.get(a_key)
        if not ast:
            ast = {
                "artist": ev["artist_name"],
                "image_url": ev["artist_image_url"],
                "genres": ev["genres"],
                "plays": 0,
                "measured_ms": 0,
                "estimated_ms": 0,
                "days": set(),
                "months": Counter(),
                "tracks": set(),
                "albums": set(),
                "dates": [],
                "first_played": ev["played_at_utc"],
                "last_played": ev["played_at_utc"],
            }
            artist_stats[a_key] = ast
        ast["plays"] += 1
        if not ast["image_url"] and ev["artist_image_url"]:
            ast["image_url"] = ev["artist_image_url"]
        if not ast["genres"] and ev["genres"]:
            ast["genres"] = ev["genres"]
        if ev["measured_ms"] is not None:
            ast["measured_ms"] += ev["measured_ms"]
        ast["estimated_ms"] += ev["estimated_ms"]
        ast["days"].add(d_str)
        ast["months"][m_str] += 1
        ast["tracks"].add(ev["track_key"])
        ast["albums"].add(ev["album_key"])
        ast["dates"].append(dt_l.date())
        ast["last_played"] = ev["played_at_utc"]

        # Track aggregation
        t_key = ev["track_key"] or f"{ev['track_name']}::{a_key}"
        tst = track_stats.get(t_key)
        if not tst:
            tst = {
                "track_key": t_key,
                "track": ev["track_name"],
                "artist": ev["artist_name"],
                "album": ev["album_name"],
                "album_image_url": ev["album_image_url"],
                "artist_image_url": ev["artist_image_url"],
                "preview_url": ev["preview_url"],
                "spotify_id": ev["track_spotify_id"],
                "spotify_uri": ev["spotify_uri"],
                "popularity": ev["popularity"],
                "plays": 0,
                "measured_ms": 0,
                "estimated_ms": 0,
                "days": Counter(),
                "months": Counter(),
                "dates": [],
                "first_played": ev["played_at_utc"],
                "last_played": ev["played_at_utc"],
            }
            track_stats[t_key] = tst
        tst["plays"] += 1
        if not tst["album_image_url"] and ev["album_image_url"]:
            tst["album_image_url"] = ev["album_image_url"]
        if not tst["preview_url"] and ev["preview_url"]:
            tst["preview_url"] = ev["preview_url"]
        if not tst["spotify_id"] and ev["track_spotify_id"]:
            tst["spotify_id"] = ev["track_spotify_id"]
        if ev["measured_ms"] is not None:
            tst["measured_ms"] += ev["measured_ms"]
        tst["estimated_ms"] += ev["estimated_ms"]
        tst["days"][d_str] += 1
        tst["months"][m_str] += 1
        tst["dates"].append(dt_l.date())
        tst["last_played"] = ev["played_at_utc"]

        # Album aggregation
        al_key = ev["album_key"] or f"{ev['album_name']}::{a_key}"
        alst = album_stats.get(al_key)
        if not alst:
            alst = {
                "album_key": al_key,
                "album": ev["album_name"],
                "artist": ev["artist_name"],
                "image_url": ev["album_image_url"] or ev["artist_image_url"],
                "release_date": ev["album_release_date"],
                "total_tracks": ev["album_total_tracks"],
                "plays": 0,
                "measured_ms": 0,
                "estimated_ms": 0,
                "distinct_tracks": set(),
                "days": set(),
                "months": Counter(),
            }
            album_stats[al_key] = alst
        alst["plays"] += 1
        if not alst["image_url"] and (ev["album_image_url"] or ev["artist_image_url"]):
            alst["image_url"] = ev["album_image_url"] or ev["artist_image_url"]
        if alst["total_tracks"] is None and ev["album_total_tracks"] is not None:
            alst["total_tracks"] = ev["album_total_tracks"]
        if ev["measured_ms"] is not None:
            alst["measured_ms"] += ev["measured_ms"]
        alst["estimated_ms"] += ev["estimated_ms"]
        alst["distinct_tracks"].add(ev["track_key"])
        alst["days"].add(d_str)
        alst["months"][m_str] += 1

    active_days = len(day_counts)
    span_days = max(1, (local_dates[-1] - local_dates[0]).days + 1)
    total_active_months = max(1, len(month_buckets))
    measured_coverage_pct = round((measured_events_count / total_plays) * 100.0, 1)

    # Artist rankings & loyalty
    artist_list = []
    returning_artists = []
    new_artists_in_window = []
    for a_key, ast in artist_stats.items():
        months_count = len(ast["months"])
        distinct_days = len(ast["days"])
        spread_score = months_count / total_active_months
        day_consistency = min(1.0, distinct_days / max(active_days * 0.25, 1.0))
        share = ast["plays"] / total_plays
        loyalty_score = round(min(100.0, (spread_score * 50.0) + (day_consistency * 30.0) + (min(share * 5.0, 1.0) * 20.0)), 1)
        loyalty_label = (
            "Year-round anchor"
            if months_count >= max(2, int(total_active_months * 0.6)) and distinct_days >= 10
            else ("Intense burst" if ast["plays"] >= 20 and months_count <= 2 else "Steady rotation")
        )
        # Check comeback gap (>= 30 days)
        dates_sorted = sorted(set(ast["dates"]))
        max_gap = 0
        for d1, d2 in zip(dates_sorted, dates_sorted[1:]):
            g = (d2 - d1).days
            if g > max_gap:
                max_gap = g
        if max_gap >= 30 and ast["plays"] >= 5:
            returning_artists.append({"artist": ast["artist"], "gap_days": max_gap, "plays": ast["plays"], "image_url": ast["image_url"]})

        if prior_artists and a_key not in prior_artists:
            new_artists_in_window.append({"artist": ast["artist"], "plays": ast["plays"], "first_played": ast["first_played"], "image_url": ast["image_url"]})

        # First half vs second half growth
        sorted_m = sorted(month_buckets.keys())
        mid = len(sorted_m) // 2
        if len(sorted_m) >= 2:
            first_half = sum(ast["months"].get(m, 0) for m in sorted_m[:mid])
            second_half = sum(ast["months"].get(m, 0) for m in sorted_m[mid:])
            growth_delta = second_half - first_half
        else:
            growth_delta = 0

        artist_list.append({
            "artist": ast["artist"],
            "image_url": ast["image_url"],
            "genres": ast["genres"][:4],
            "plays": ast["plays"],
            "share_pct": round((ast["plays"] / total_plays) * 100.0, 2),
            "distinct_days": distinct_days,
            "months_present": months_count,
            "unique_tracks_played": len(ast["tracks"]),
            "unique_albums_played": len(ast["albums"]),
            "measured_ms": ast["measured_ms"],
            "estimated_ms": ast["estimated_ms"],
            "loyalty_score": loyalty_score,
            "loyalty_label": loyalty_label,
            "max_gap_days": max_gap,
            "growth_delta": growth_delta,
        })

    top_artists = sorted(artist_list, key=lambda x: (x["plays"], x["distinct_days"]), reverse=True)

    # Track rankings & insights
    track_list = []
    forgotten_candidates = []
    sorted_m_all = sorted(month_buckets.keys())
    recent_tail_months = set(sorted_m_all[-max(1, len(sorted_m_all) // 4) :]) if len(sorted_m_all) >= 4 else set()

    for t_key, tst in track_stats.items():
        distinct_days = len(tst["days"])
        max_single_day_item = tst["days"].most_common(1)[0]
        top_month_item = tst["months"].most_common(1)[0]
        dates_sorted = sorted(set(tst["dates"]))
        max_gap = max(((d2 - d1).days for d1, d2 in zip(dates_sorted, dates_sorted[1:])), default=0)
        span_track_days = (dates_sorted[-1] - dates_sorted[0]).days + 1 if dates_sorted else 0

        if recent_tail_months and tst["plays"] >= 8 and not any(m in recent_tail_months for m in tst["months"]):
            forgotten_candidates.append({
                "track": tst["track"],
                "artist": tst["artist"],
                "plays": tst["plays"],
                "last_played": tst["last_played"],
                "album_image_url": tst["album_image_url"],
            })

        track_list.append({
            "track_key": t_key,
            "track": tst["track"],
            "artist": tst["artist"],
            "album": tst["album"],
            "album_image_url": tst["album_image_url"],
            "artist_image_url": tst["artist_image_url"],
            "preview_url": tst["preview_url"],
            "spotify_id": tst["spotify_id"],
            "spotify_uri": tst["spotify_uri"],
            "popularity": tst["popularity"],
            "plays": tst["plays"],
            "distinct_days": distinct_days,
            "months_present": len(tst["months"]),
            "measured_ms": tst["measured_ms"],
            "estimated_ms": tst["estimated_ms"],
            "max_single_day_plays": max_single_day_item[1],
            "max_single_day_date": max_single_day_item[0],
            "peak_month": top_month_item[0],
            "peak_month_plays": top_month_item[1],
            "max_gap_days": max_gap,
            "span_days": span_track_days,
        })

    top_tracks = sorted(track_list, key=lambda x: (x["plays"], x["distinct_days"]), reverse=True)

    # Album rankings & exploration %
    album_list = []
    for al_key, alst in album_stats.items():
        if alst["album"].lower() == "unknown album":
            continue
        distinct_t = len(alst["distinct_tracks"])
        tot_t = alst["total_tracks"]
        exploration_pct = round(min(100.0, (distinct_t / tot_t) * 100.0), 1) if (tot_t and tot_t > 0) else None
        top_m = alst["months"].most_common(1)[0]
        album_list.append({
            "album_key": al_key,
            "album": alst["album"],
            "artist": alst["artist"],
            "image_url": alst["image_url"],
            "release_date": alst["release_date"],
            "total_tracks": tot_t,
            "distinct_tracks_played": distinct_t,
            "exploration_pct": exploration_pct,
            "plays": alst["plays"],
            "distinct_days": len(alst["days"]),
            "months_present": len(alst["months"]),
            "measured_ms": alst["measured_ms"],
            "estimated_ms": alst["estimated_ms"],
            "peak_month": top_m[0],
            "peak_month_plays": top_m[1],
        })

    top_albums_by_plays = sorted(album_list, key=lambda x: (x["plays"], x["distinct_tracks_played"]), reverse=True)
    top_albums_by_time = sorted(
        album_list,
        key=lambda x: (x["measured_ms"] if measured_events_count > 0 else x["estimated_ms"], x["plays"]),
        reverse=True,
    )

    # Genres
    shannon_h, shannon_evenness = _compute_shannon_diversity(genre_counts)
    total_genre_hits = sum(genre_counts.values())
    top_genres = [
        {
            "genre": g.title(),
            "raw_genre": g,
            "plays": cnt,
            "share_pct": round((cnt / total_genre_hits) * 100.0, 2) if total_genre_hits else 0.0,
        }
        for g, cnt in genre_counts.most_common(top_limit)
    ]

    # Habits & 24h clock
    hours_map = {f"{h:02d}": hour_counts.get(h, 0) for h in range(24)}
    hour_details = {}
    for h in range(24):
        top_a = hour_artists[h].most_common(3)
        top_t = hour_tracks[h].most_common(3)
        hour_details[f"{h:02d}"] = {
            "plays": hour_counts.get(h, 0),
            "top_artists": [{"artist": a, "plays": c} for a, c in top_a],
            "top_tracks": [{"track": t, "plays": c} for t, c in top_t],
        }

    weekday_order = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
    weekdays_map = {d: weekday_counts.get(d, 0) for d in weekday_order}
    most_active_hr = max(range(24), key=lambda h: hour_counts.get(h, 0))
    least_active_hr = min(range(24), key=lambda h: hour_counts.get(h, 0))
    most_active_wd = max(weekday_order, key=lambda d: weekday_counts.get(d, 0))
    least_active_wd = min(weekday_order, key=lambda d: weekday_counts.get(d, 0))
    most_active_day_item = day_counts.most_common(1)[0]
    busiest_week_item = week_counts.most_common(1)[0]
    streak, longest_gap = _compute_streaks_and_gaps(local_dates)

    tod_map = {k: tod_counts.get(k, 0) for k in ("Morning", "Afternoon", "Evening", "Night")}
    tod_pct = {k: round((v / total_plays) * 100.0, 1) for k, v in tod_map.items()}

    # Monthly evolution & narrative
    seen_artists_so_far = set(prior_artists)
    monthly_timeline = []
    prev_genre_vec: Optional[Counter] = None
    biggest_shift = None
    max_shift_distance = -1.0

    for m_str in sorted_m_all:
        mb = month_buckets[m_str]
        m_plays = mb["plays"]
        m_top_artist = mb["artists"].most_common(1)[0]
        m_top_track_key, m_top_track_cnt = mb["tracks"].most_common(1)[0]
        m_top_track_obj = track_stats.get(m_top_track_key, {})
        m_top_album_key, m_top_album_cnt = mb["albums"].most_common(1)[0]
        m_top_album_obj = album_stats.get(m_top_album_key, {})
        m_dom_genre = mb["genres"].most_common(1)[0] if mb["genres"] else ("Unknown", 0)
        m_shannon, _ = _compute_shannon_diversity(mb["genres"])
        m_repeat = round(m_plays / max(len(mb["tracks"]), 1), 2)

        new_in_month = [a for a in mb["artists"] if a.strip().lower() not in seen_artists_so_far]
        for a in mb["artists"]:
            seen_artists_so_far.add(a.strip().lower())

        # Cosine distance between consecutive genre distributions
        if prev_genre_vec and mb["genres"]:
            all_g = set(prev_genre_vec.keys()) | set(mb["genres"].keys())
            dot = sum(prev_genre_vec.get(g, 0) * mb["genres"].get(g, 0) for g in all_g)
            n1 = math.sqrt(sum(v * v for v in prev_genre_vec.values()))
            n2 = math.sqrt(sum(v * v for v in mb["genres"].values()))
            sim = (dot / (n1 * n2)) if (n1 > 0 and n2 > 0) else 1.0
            dist = round(1.0 - sim, 3)
            if dist > max_shift_distance:
                max_shift_distance = dist
                prev_dom = prev_genre_vec.most_common(1)[0][0].title()
                curr_dom = m_dom_genre[0].title() if m_dom_genre[0] != "Unknown" else "Unknown"
                biggest_shift = {
                    "from_month": monthly_timeline[-1]["month"],
                    "to_month": m_str,
                    "shift_score": dist,
                    "from_genre": prev_dom,
                    "to_genre": curr_dom,
                }
        if mb["genres"]:
            prev_genre_vec = mb["genres"]

        monthly_timeline.append({
            "month": m_str,
            "plays": m_plays,
            "active_days": len(mb["days"]),
            "unique_artists": len(mb["artists"]),
            "unique_tracks": len(mb["tracks"]),
            "new_artists_count": len(new_in_month),
            "repeat_ratio": m_repeat,
            "genre_diversity": m_shannon,
            "top_artist": {"artist": m_top_artist[0], "plays": m_top_artist[1]},
            "top_track": {
                "track": m_top_track_obj.get("track", "Unknown"),
                "artist": m_top_track_obj.get("artist", ""),
                "plays": m_top_track_cnt,
            },
            "top_album": {
                "album": m_top_album_obj.get("album", "Unknown Album"),
                "artist": m_top_album_obj.get("artist", ""),
                "plays": m_top_album_cnt,
            },
            "dominant_genre": m_dom_genre[0].title() if m_dom_genre[0] != "Unknown" else "Unknown",
        })

    most_active_month_item = max(monthly_timeline, key=lambda x: x["plays"])
    most_diverse_month = max(monthly_timeline, key=lambda x: x["genre_diversity"])
    most_repetitive_month = max(monthly_timeline, key=lambda x: x["repeat_ratio"])
    discovery_month = max(monthly_timeline, key=lambda x: x["new_artists_count"])

    # Emerging & declining genres (first half vs second half)
    emerging_genres = []
    declining_genres = []
    if len(sorted_m_all) >= 2:
        mid = len(sorted_m_all) // 2
        g_first = Counter()
        g_second = Counter()
        for m in sorted_m_all[:mid]:
            g_first.update(month_buckets[m]["genres"])
        for m in sorted_m_all[mid:]:
            g_second.update(month_buckets[m]["genres"])
        f_tot = max(sum(g_first.values()), 1)
        s_tot = max(sum(g_second.values()), 1)
        for g in set(g_first.keys()) | set(g_second.keys()):
            diff_pct = round(((g_second.get(g, 0) / s_tot) - (g_first.get(g, 0) / f_tot)) * 100.0, 2)
            if diff_pct >= 0.5:
                emerging_genres.append({"genre": g.title(), "delta_pct": diff_pct, "later_plays": g_second.get(g, 0)})
            elif diff_pct <= -0.5:
                declining_genres.append({"genre": g.title(), "delta_pct": diff_pct, "earlier_plays": g_first.get(g, 0)})
        emerging_genres.sort(key=lambda x: x["delta_pct"], reverse=True)
        declining_genres.sort(key=lambda x: x["delta_pct"])

    narratives = []
    if len(monthly_timeline) >= 2:
        m0 = monthly_timeline[0]
        m_last = monthly_timeline[-1]
        if m0["dominant_genre"] != "Unknown" and m_last["dominant_genre"] != "Unknown":
            if m0["dominant_genre"] == m_last["dominant_genre"]:
                narratives.append(
                    f"From {m0['month']} to {m_last['month']}, {m0['dominant_genre']} remained your anchor genre, led by {m_last['top_artist']['artist']} late in the period."
                )
            else:
                narratives.append(
                    f"In {m0['month']}, your listening leaned toward {m0['dominant_genre']}; by {m_last['month']}, {m_last['dominant_genre']} took the lead."
                )
        if biggest_shift and biggest_shift["from_genre"] != biggest_shift["to_genre"]:
            narratives.append(
                f"Your biggest stylistic shift happened between {biggest_shift['from_month']} ({biggest_shift['from_genre']}) and {biggest_shift['to_month']} ({biggest_shift['to_genre']})."
            )
    if top_artists:
        narratives.append(
            f"{top_artists[0]['artist']} topped your archive with {top_artists[0]['plays']} recorded plays across {top_artists[0]['distinct_days']} distinct days."
        )

    # First & latest play in window
    first_ev = events[0]
    last_ev = events[-1]
    first_play = {
        "played_at_utc": first_ev["played_at_utc"],
        "played_at_local": first_ev["dt_local"].strftime("%Y-%m-%d %H:%M:%S"),
        "track": first_ev["track_name"],
        "artist": first_ev["artist_name"],
        "album": first_ev["album_name"],
        "album_image_url": first_ev["album_image_url"],
        "artist_image_url": first_ev["artist_image_url"],
        "preview_url": first_ev["preview_url"],
        "spotify_id": first_ev["track_spotify_id"],
    }
    latest_play = {
        "played_at_utc": last_ev["played_at_utc"],
        "played_at_local": last_ev["dt_local"].strftime("%Y-%m-%d %H:%M:%S"),
        "track": last_ev["track_name"],
        "artist": last_ev["artist_name"],
        "album": last_ev["album_name"],
        "album_image_url": last_ev["album_image_url"],
    }

    # Unexpected discoveries
    one_hit_wonders = [a for a in top_artists if a["plays"] == 1][:10]
    hidden_obsession = max(
        [a for a in top_artists if a["plays"] >= 15 and a["unique_tracks_played"] <= 3] or top_artists[:1],
        key=lambda x: x["plays"] / max(x["unique_tracks_played"], 1),
        default=None,
    )
    deep_cut_albums = [a for a in album_list if a["exploration_pct"] is not None and a["total_tracks"] and a["total_tracks"] >= 6]
    deep_cut_top = max(deep_cut_albums, key=lambda x: x["exploration_pct"], default=None)

    top5_plays = sum(a["plays"] for a in top_artists[:5])
    top5_conc = round((top5_plays / total_plays) * 100.0, 1)
    avg_tracks_per_album = round(sum(len(al["distinct_tracks"]) for al in album_stats.values()) / max(len(album_stats), 1), 2)
    pre_2020_share = round((pre_2020_count / dated_releases_count) * 100.0, 1) if dated_releases_count > 0 else 0.0

    new_tracks_in_window_count = (
        sum(1 for tk in track_stats.keys() if tk not in prior_tracks)
        if prior_tracks
        else len(track_stats)
    )
    new_artists_count = len(new_artists_in_window) if prior_artists else len(artist_stats)
    new_artist_share_pct = round((new_artists_count / max(len(artist_stats), 1)) * 100.0, 1)

    measured_hours = round(measured_ms_total / 3600000.0, 1) if measured_events_count > 0 else None
    est_hours = round(estimated_ms_total / 3600000.0, 1)
    if measured_events_count == total_plays:
        duration_note = "100% of plays in this window have measured listening duration from Spotify exports."
    elif measured_events_count > 0:
        duration_note = (
            f"{measured_coverage_pct}% of plays ({measured_events_count:,}) have measured duration from exports; "
            f"track-duration estimate across all plays is {est_hours:,} hrs."
        )
    else:
        duration_note = (
            f"Measured listening duration is unavailable for API-only/legacy unverified records in this window "
            f"(estimated track-length sum: {est_hours:,} hrs)."
        )

    payload: dict[str, Any] = {
        "window": {
            "label": window.label,
            "range": range_name,
            "year": year,
            "month": month,
            "start_date": start_date,
            "end_date": end_date,
            "tz_offset_minutes": tz_offset_minutes,
            "available_years": avail_years,
        },
        "overview": {
            "total_plays": total_plays,
            "unique_tracks": len(track_stats),
            "unique_artists": len(artist_stats),
            "unique_albums": len(album_stats),
            "active_days": active_days,
            "span_days": span_days,
            "avg_plays_per_day": round(total_plays / span_days, 1),
            "avg_plays_per_active_day": round(total_plays / max(active_days, 1), 1),
            "measured_listening_ms": measured_ms_total,
            "measured_listening_hours": measured_hours,
            "measured_events_count": measured_events_count,
            "measured_coverage_pct": measured_coverage_pct,
            "estimated_track_duration_ms": estimated_ms_total,
            "estimated_track_duration_hours": est_hours,
            "duration_note": duration_note,
            "first_play": first_play,
            "first_play_2026": first_2026,
            "latest_play": latest_play,
        },
        "artists": {
            "top": top_artists[:top_limit],
            "total_unique": len(artist_stats),
            "insights": {
                "most_played": top_artists[0] if top_artists else None,
                "most_consistent": max(top_artists, key=lambda x: (x["months_present"], x["distinct_days"]), default=None),
                "most_listening_time": max(
                    top_artists,
                    key=lambda x: x["measured_ms"] if measured_events_count > 0 else x["estimated_ms"],
                    default=None,
                ),
                "most_diverse_catalogue": max(top_artists, key=lambda x: (x["unique_tracks_played"], x["unique_albums_played"]), default=None),
                "biggest_rising": max(top_artists, key=lambda x: x["growth_delta"], default=None),
                "most_revisited": max(returning_artists, key=lambda x: (x["gap_days"], x["plays"]), default=None),
                "long_distance_relationship": max(top_artists, key=lambda x: (x["months_present"], x["plays"]), default=None),
                "most_recently_discovered": sorted(new_artists_in_window, key=lambda x: x["first_played"], reverse=True)[0]
                if new_artists_in_window
                else None,
            },
        },
        "tracks": {
            "top": top_tracks[:top_limit],
            "total_unique": len(track_stats),
            "insights": {
                "most_played": top_tracks[0] if top_tracks else None,
                "most_days": max(top_tracks, key=lambda x: (x["distinct_days"], x["plays"]), default=None),
                "highest_single_day": max(top_tracks, key=lambda x: x["max_single_day_plays"], default=None),
                "longest_running": max(top_tracks, key=lambda x: (x["months_present"], x["span_days"]), default=None),
                "biggest_one_month_obsession": max(top_tracks, key=lambda x: x["peak_month_plays"], default=None),
                "returned_after_long_gap": max(top_tracks, key=lambda x: (x["max_gap_days"], x["plays"]), default=None),
                "forgotten_favourite": sorted(forgotten_candidates, key=lambda x: x["plays"], reverse=True)[0] if forgotten_candidates else None,
            },
        },
        "albums": {
            "top": top_albums_by_plays[:top_limit],
            "top_by_time": top_albums_by_time[:top_limit],
            "total_unique": len(album_stats),
            "insights": {
                "most_played_by_plays": top_albums_by_plays[0] if top_albums_by_plays else None,
                "most_played_by_time": top_albums_by_time[0] if top_albums_by_time else None,
                "most_different_tracks": max(album_list, key=lambda x: (x["distinct_tracks_played"], x["plays"]), default=None),
                "most_consistently_revisited": max(album_list, key=lambda x: (x["months_present"], x["distinct_days"]), default=None),
                "highest_exploration": deep_cut_top,
            },
        },
        "genres": {
            "top": top_genres,
            "unique_genres": len(genre_counts),
            "shannon_diversity_index": shannon_h,
            "normalized_evenness": shannon_evenness,
            "metadata_coverage_pct": round((genre_tagged_plays / total_plays) * 100.0, 1),
            "top_genre_loyalty_pct": top_genres[0]["share_pct"] if top_genres else 0.0,
            "emerging": emerging_genres[:8],
            "declining": declining_genres[:8],
        },
        "habits": {
            "hours": hours_map,
            "hour_details": hour_details,
            "weekdays": weekdays_map,
            "time_of_day": tod_map,
            "time_of_day_pct": tod_pct,
            "seasons": dict(season_counts),
            "most_active_hour": f"{most_active_hr:02d}",
            "most_active_hour_label": f"{most_active_hr:02d}:00–{most_active_hr:02d}:59",
            "least_active_hour": f"{least_active_hr:02d}",
            "most_active_weekday": most_active_wd,
            "least_active_weekday": least_active_wd,
            "most_active_month": most_active_month_item,
            "most_active_day": {"date": most_active_day_item[0], "plays": most_active_day_item[1]},
            "busiest_week": {"week": busiest_week_item[0], "plays": busiest_week_item[1]},
            "longest_streak": streak,
            "longest_gap": longest_gap,
        },
        "evolution": {
            "months": monthly_timeline,
            "narratives": narratives,
            "biggest_shift": biggest_shift,
            "most_diverse_month": most_diverse_month,
            "most_repetitive_month": most_repetitive_month,
            "discovery_month": discovery_month,
        },
        "discovery": {
            "new_to_library_artists_count": new_artists_count,
            "new_to_library_artist_share_pct": new_artist_share_pct,
            "new_to_library_tracks_count": new_tracks_in_window_count,
            "returning_artists_count": len(returning_artists),
            "new_artists_sample": sorted(new_artists_in_window, key=lambda x: x["plays"], reverse=True)[:10],
            "returning_artists_sample": sorted(returning_artists, key=lambda x: x["gap_days"], reverse=True)[:10],
        },
        "behaviour": {
            "repeat_listening_ratio": round(total_plays / max(len(track_stats), 1), 2),
            "top5_artist_concentration_pct": top5_conc,
            "avg_tracks_per_album": avg_tracks_per_album,
            "pre_2020_release_share_pct": pre_2020_share,
        },
        "discoveries": {
            "one_hit_wonders_count": sum(1 for a in artist_list if a["plays"] == 1),
            "one_hit_wonders_sample": one_hit_wonders,
            "hidden_obsession": hidden_obsession,
            "comeback_artist": max(returning_artists, key=lambda x: x["gap_days"], default=None),
            "forgotten_favourite": sorted(forgotten_candidates, key=lambda x: x["plays"], reverse=True)[0] if forgotten_candidates else None,
            "deep_cut_champion": deep_cut_top,
            "discovery_month": discovery_month,
            "musical_marathon": {"date": most_active_day_item[0], "plays": most_active_day_item[1]},
            "repeat_offender": max(top_tracks, key=lambda x: x["max_single_day_plays"], default=None),
            "long_distance_relationship": max(top_artists, key=lambda x: (x["months_present"], x["plays"]), default=None),
        },
    }
    payload["personality"] = _compute_personalities(payload)
    return payload


def get_hour_breakdown(db_path: Path, hour: int, *, range_name: str = "all", year: Optional[int] = None, month: Optional[int] = None, start_date: Optional[str] = None, end_date: Optional[str] = None, tz_offset_minutes: int = 60) -> dict:
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    window = build_time_window(range_name=range_name, year=year, month=month, start_date=start_date, end_date=end_date, tz_offset_minutes=tz_offset_minutes)
    events = [ev for ev in _load_events(conn, window) if ev["hour"] == hour]
    conn.close()

    artists = Counter(ev["artist_name"] for ev in events)
    tracks = Counter((ev["track_name"], ev["artist_name"]) for ev in events)
    return {
        "hour": f"{hour:02d}",
        "total_plays": len(events),
        "top_artists": [{"artist": a, "plays": c} for a, c in artists.most_common(10)],
        "top_tracks": [{"track": t[0], "artist": t[1], "plays": c} for t, c in tracks.most_common(10)],
        "recent_events": [
            {
                "played_at_local": ev["dt_local"].strftime("%Y-%m-%d %H:%M"),
                "track": ev["track_name"],
                "artist": ev["artist_name"],
                "album": ev["album_name"],
            }
            for ev in reversed(events[-25:])
        ],
    }


def get_diary_calendar(db_path: Path, month_str: Optional[str] = None, tz_offset_minutes: int = 60) -> dict:
    """Return daily play counts for a YYYY-MM month (defaults to latest active month in archive)."""
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    tz = timezone(timedelta(minutes=tz_offset_minutes))
    if not month_str:
        row = conn.execute("SELECT MAX(played_at_utc) FROM listening_events").fetchone()
        if row and row[0]:
            month_str = parse_utc_datetime(row[0]).astimezone(tz).strftime("%Y-%m")
        else:
            month_str = datetime.now(tz).strftime("%Y-%m")

    y, m = map(int, month_str.split("-"))
    window = build_time_window(year=y, month=m, tz_offset_minutes=tz_offset_minutes)
    events = _load_events(conn, window)
    conn.close()

    days: dict[str, dict[str, Any]] = {}
    for ev in events:
        d = ev["date_str"]
        item = days.setdefault(d, {"date": d, "plays": 0, "artists": Counter()})
        item["plays"] += 1
        item["artists"][ev["artist_name"]] += 1

    day_list = [
        {"date": d, "plays": info["plays"], "top_artist": info["artists"].most_common(1)[0][0]}
        for d, info in sorted(days.items())
    ]
    return {"month": month_str, "days": day_list, "total_plays": len(events)}


def get_diary_day(db_path: Path, date_str: str, tz_offset_minutes: int = 60) -> dict:
    """Return complete Listening Diary breakdown for a specific YYYY-MM-DD local date."""
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    window = build_time_window(start_date=date_str, end_date=date_str, tz_offset_minutes=tz_offset_minutes)
    events = _load_events(conn, window)

    # Compute overall average plays per active day for comparison
    row = conn.execute(
        "SELECT COUNT(*), COUNT(DISTINCT substr(played_at_utc, 1, 10)) FROM listening_events"
    ).fetchone()
    conn.close()
    avg_daily = round((row[0] / max(row[1], 1)), 1) if row and row[0] else 0.0

    artists = Counter(ev["artist_name"] for ev in events)
    albums = Counter((ev["album_name"], ev["artist_name"], ev["album_image_url"]) for ev in events)
    genres = Counter()
    hours = {f"{h:02d}": 0 for h in range(24)}
    for ev in events:
        hours[f"{ev['hour']:02d}"] += 1
        for g in ev["genres"]:
            genres[g] += 1

    return {
        "date": date_str,
        "total_plays": len(events),
        "archive_avg_plays_per_active_day": avg_daily,
        "vs_avg_delta": round(len(events) - avg_daily, 1),
        "top_artist": artists.most_common(1)[0] if artists else None,
        "dominant_genre": genres.most_common(1)[0][0].title() if genres else "Unknown",
        "hours": hours,
        "albums_explored": [
            {"album": al[0], "artist": al[1], "image_url": al[2], "plays": c}
            for al, c in albums.most_common(10)
        ],
        "timeline": [
            {
                "time_local": ev["dt_local"].strftime("%H:%M:%S"),
                "track": ev["track_name"],
                "artist": ev["artist_name"],
                "album": ev["album_name"],
                "album_image_url": ev["album_image_url"],
                "preview_url": ev["preview_url"],
                "spotify_id": ev["track_spotify_id"],
            }
            for ev in events
        ],
    }


def get_entity_detail(db_path: Path, kind: str, query: str, tz_offset_minutes: int = 60) -> dict:
    """Detailed history view for an artist, album, or track."""
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    window = build_time_window(range_name="all", tz_offset_minutes=tz_offset_minutes)
    events = _load_events(conn, window)
    conn.close()

    q_low = query.strip().lower()
    if kind == "artist":
        matched = [ev for ev in events if ev["artist_name"].strip().lower() == q_low]
    elif kind == "album":
        matched = [ev for ev in events if ev["album_key"] == query or ev["album_name"].strip().lower() == q_low]
    else:
        matched = [ev for ev in events if ev["track_key"] == query or ev["track_name"].strip().lower() == q_low]

    if not matched:
        return {"found": False, "kind": kind, "query": query, "plays": 0}

    months = Counter(ev["month_str"] for ev in matched)
    tracks = Counter(ev["track_name"] for ev in matched)
    albums = Counter(ev["album_name"] for ev in matched)
    return {
        "found": True,
        "kind": kind,
        "name": matched[0]["artist_name"] if kind == "artist" else (matched[0]["album_name"] if kind == "album" else matched[0]["track_name"]),
        "subtitle": matched[0]["artist_name"] if kind != "artist" else ", ".join(g.title() for g in matched[0]["genres"][:5]),
        "image_url": matched[0]["artist_image_url"] if kind == "artist" else (matched[0]["album_image_url"] or matched[0]["artist_image_url"]),
        "plays": len(matched),
        "first_played": matched[0]["dt_local"].strftime("%Y-%m-%d %H:%M"),
        "last_played": matched[-1]["dt_local"].strftime("%Y-%m-%d %H:%M"),
        "monthly_plays": [{"month": m, "plays": c} for m, c in sorted(months.items())],
        "top_tracks": [{"track": t, "plays": c} for t, c in tracks.most_common(10)],
        "top_albums": [{"album": a, "plays": c} for a, c in albums.most_common(10)],
    }
