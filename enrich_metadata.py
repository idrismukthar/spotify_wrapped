import time
from pathlib import Path
from typing import Optional
import requests

from db import (
    DEFAULT_DB_PATH,
    ensure_v2_schema,
    get_connection,
    upsert_album_metadata,
    upsert_artist_metadata,
    utc_now_iso,
)
from spotify_auth import get_spotify_client


def _best_image(images: Optional[list[dict]]) -> Optional[str]:
    if not images:
        return None
    return images[0].get("url")


def fetch_itunes_preview(track_name: str, artist_name: str) -> Optional[str]:
    """Lookup a public 30s audio preview URL from iTunes Search API when Spotify preview_url is unavailable."""
    try:
        term = f"{track_name} {artist_name}".strip()
        resp = requests.get(
            "https://itunes.apple.com/search",
            params={"term": term, "media": "music", "entity": "song", "limit": 3},
            timeout=4,
        )
        if resp.status_code != 200:
            return None
        results = resp.json().get("results", [])
        if not results:
            return None
        t_low = track_name.lower().strip()
        a_low = artist_name.lower().strip()
        for item in results:
            if (
                item.get("previewUrl")
                and a_low in (item.get("artistName") or "").lower()
                and t_low.split("(")[0].strip() in (item.get("trackName") or "").lower()
            ):
                return item["previewUrl"]
        for item in results:
            if item.get("previewUrl"):
                return item["previewUrl"]
    except Exception:
        return None
    return None


def enrich_top_entities(
    db_path: Path = DEFAULT_DB_PATH,
    *,
    artist_limit: int = 35,
    album_limit: int = 35,
    track_limit: int = 25,
    start_date: Optional[str] = None,
    include_spotify: bool = True,
    include_previews: bool = True,
) -> dict:
    """
    Enrich top artists, albums, and tracks with Spotify artwork, genres, release dates,
    track counts, and 30s audio previews, caching all results in SQLite.
    """
    conn = get_connection(db_path)
    ensure_v2_schema(conn)
    cur = conn.cursor()

    where_clause = "WHERE played_at_utc >= ?" if start_date else ""
    params = (start_date,) if start_date else ()

    sp = None
    spotify_error = None
    if include_spotify:
        try:
            sp = get_spotify_client(scope="user-read-recently-played")
        except Exception as exc:
            spotify_error = str(exc)

    artists_enriched = 0
    albums_enriched = 0
    previews_enriched = 0

    if sp is not None:
        # 1. Top artists needing image or complete metadata
        top_artist_rows = cur.execute(
            f"""
            SELECT e.primary_artist_name AS name, COUNT(*) AS plays,
                   a.artist_key, a.spotify_id, a.image_url, a.metadata_status
            FROM listening_events e
            LEFT JOIN artists a ON lower(e.primary_artist_name) = lower(a.name)
            {where_clause}
            GROUP BY lower(e.primary_artist_name)
            ORDER BY plays DESC
            LIMIT ?
            """,
            (*params, artist_limit),
        ).fetchall()

        batch_ids = []
        search_names = []
        for row in top_artist_rows:
            if row["image_url"] and row["metadata_status"] == "complete":
                continue
            if row["spotify_id"]:
                batch_ids.append(row["spotify_id"])
            else:
                search_names.append(row["name"])

        for i in range(0, len(batch_ids), 50):
            chunk = batch_ids[i : i + 50]
            try:
                resp = sp.artists(chunk)
                for obj in resp.get("artists", []) or []:
                    if not obj:
                        continue
                    upsert_artist_metadata(
                        conn,
                        name=obj.get("name", "Unknown Artist"),
                        spotify_id=obj.get("id"),
                        image_url=_best_image(obj.get("images")),
                        popularity=obj.get("popularity"),
                        followers=(obj.get("followers") or {}).get("total"),
                        genres=obj.get("genres") or [],
                        metadata_status="complete",
                    )
                    artists_enriched += 1
            except Exception:
                pass

        for name in search_names:
            try:
                res = sp.search(q=f'artist:"{name}"', type="artist", limit=3)
                items = res.get("artists", {}).get("items", []) or []
                chosen = None
                for it in items:
                    if (it.get("name") or "").strip().lower() == name.strip().lower():
                        chosen = it
                        break
                if not chosen and items:
                    chosen = items[0]
                if chosen:
                    upsert_artist_metadata(
                        conn,
                        name=name,
                        spotify_id=chosen.get("id"),
                        image_url=_best_image(chosen.get("images")),
                        popularity=chosen.get("popularity"),
                        followers=(chosen.get("followers") or {}).get("total"),
                        genres=chosen.get("genres") or [],
                        metadata_status="complete",
                    )
                    artists_enriched += 1
                else:
                    upsert_artist_metadata(conn, name=name, metadata_status="not_found")
                time.sleep(0.08)
            except Exception:
                continue

        # 2. Top albums needing cover artwork / total_tracks / release_date
        top_album_rows = cur.execute(
            f"""
            SELECT e.album_name AS name, e.primary_artist_name AS artist_name, COUNT(*) AS plays,
                   al.album_key, al.spotify_id, al.image_url, al.total_tracks, al.metadata_status
            FROM listening_events e
            LEFT JOIN albums al ON e.album_key = al.album_key
            {where_clause}
            GROUP BY e.album_key
            ORDER BY plays DESC
            LIMIT ?
            """,
            (*params, album_limit),
        ).fetchall()

        album_batch_ids = []
        album_searches = []
        for row in top_album_rows:
            if row["image_url"] and row["total_tracks"] is not None and row["metadata_status"] == "complete":
                continue
            if row["spotify_id"]:
                album_batch_ids.append((row["spotify_id"], row["artist_name"]))
            else:
                album_searches.append((row["name"], row["artist_name"]))

        for i in range(0, len(album_batch_ids), 20):
            chunk = [x[0] for x in album_batch_ids[i : i + 20]]
            try:
                resp = sp.albums(chunk)
                for obj in resp.get("albums", []) or []:
                    if not obj:
                        continue
                    art_name = (obj.get("artists") or [{}])[0].get("name", "Unknown Artist")
                    upsert_album_metadata(
                        conn,
                        name=obj.get("name", "Unknown Album"),
                        primary_artist_name=art_name,
                        spotify_id=obj.get("id"),
                        release_date=obj.get("release_date"),
                        total_tracks=obj.get("total_tracks"),
                        image_url=_best_image(obj.get("images")),
                        metadata_status="complete",
                    )
                    albums_enriched += 1
            except Exception:
                pass

        for al_name, art_name in album_searches:
            if not al_name or al_name.lower() == "unknown album":
                continue
            try:
                res = sp.search(q=f'album:"{al_name}" artist:"{art_name}"', type="album", limit=3)
                items = res.get("albums", {}).get("items", []) or []
                if not items:
                    res = sp.search(q=f"{al_name} {art_name}", type="album", limit=1)
                    items = res.get("albums", {}).get("items", []) or []
                if items:
                    chosen = items[0]
                    upsert_album_metadata(
                        conn,
                        name=al_name,
                        primary_artist_name=art_name,
                        spotify_id=chosen.get("id"),
                        release_date=chosen.get("release_date"),
                        total_tracks=chosen.get("total_tracks"),
                        image_url=_best_image(chosen.get("images")),
                        metadata_status="complete",
                    )
                    albums_enriched += 1
                time.sleep(0.08)
            except Exception:
                continue

    # 3. Top tracks audio preview + spotify_id enrichment
    if include_previews or sp is not None:
        top_track_rows = cur.execute(
            f"""
            SELECT e.track_key, e.track_name, e.primary_artist_name, e.album_name, COUNT(*) AS plays,
                   t.spotify_id, t.preview_url, t.duration_ms, t.popularity
            FROM listening_events e
            LEFT JOIN tracks t ON e.track_key = t.track_key
            {where_clause}
            GROUP BY e.track_key
            ORDER BY plays DESC
            LIMIT ?
            """,
            (*params, track_limit),
        ).fetchall()

        for row in top_track_rows:
            sp_id = row["spotify_id"]
            prev_url = row["preview_url"]
            prev_src = None
            dur = row["duration_ms"]
            pop = row["popularity"]

            if sp is not None and (not sp_id or pop is None):
                try:
                    res = sp.search(
                        q=f'track:"{row["track_name"]}" artist:"{row["primary_artist_name"]}"',
                        type="track",
                        limit=1,
                    )
                    items = res.get("tracks", {}).get("items", []) or []
                    if items:
                        tr = items[0]
                        sp_id = tr.get("id") or sp_id
                        dur = tr.get("duration_ms") or dur
                        pop = tr.get("popularity") if tr.get("popularity") is not None else pop
                        if tr.get("preview_url"):
                            prev_url = tr.get("preview_url")
                            prev_src = "spotify"
                        al = tr.get("album") or {}
                        if al.get("images"):
                            upsert_album_metadata(
                                conn,
                                name=row["album_name"] or al.get("name", "Unknown Album"),
                                primary_artist_name=row["primary_artist_name"],
                                spotify_id=al.get("id"),
                                release_date=al.get("release_date"),
                                total_tracks=al.get("total_tracks"),
                                image_url=_best_image(al.get("images")),
                                metadata_status="complete",
                            )
                except Exception:
                    pass

            if include_previews and not prev_url:
                itunes_url = fetch_itunes_preview(row["track_name"], row["primary_artist_name"])
                if itunes_url:
                    prev_url = itunes_url
                    prev_src = "itunes"
                    previews_enriched += 1

            if sp_id or prev_url or pop is not None or dur is not None:
                cur.execute(
                    """
                    UPDATE tracks
                    SET spotify_id = COALESCE(?, spotify_id),
                        duration_ms = COALESCE(?, duration_ms),
                        popularity = COALESCE(?, popularity),
                        preview_url = COALESCE(?, preview_url),
                        preview_source = COALESCE(?, preview_source),
                        spotify_uri = COALESCE(?, spotify_uri),
                        updated_at = ?
                    WHERE track_key = ?
                    """,
                    (
                        sp_id,
                        dur,
                        pop,
                        prev_url,
                        prev_src,
                        f"spotify:track:{sp_id}" if sp_id else None,
                        utc_now_iso(),
                        row["track_key"],
                    ),
                )

    conn.commit()
    conn.close()
    return {
        "artists_enriched": artists_enriched,
        "albums_enriched": albums_enriched,
        "previews_enriched": previews_enriched,
        "spotify_error": spotify_error,
    }


if __name__ == "__main__":
    print(enrich_top_entities())
