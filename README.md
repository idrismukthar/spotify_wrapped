# 🎵 MY WRAPPED — Personal Music Intelligence & Interactive Archive

Turn your personal Spotify listening history into two integrated experiences powered by one verified SQLite analytics engine:

1. **My Wrapped**: A full-screen, motion-designed interactive storytelling experience with reactive canvas backgrounds, artist & album artwork, audio preview / Spotify Embed playback, interactive Top 5 → Top 20 reveals, a clickable 24-hour listening clock, rule-based Musical Personality, Musical Evolution, Unexpected Discoveries, and downloadable PNG summary cards.
2. **My Music Universe**: A permanent analytical dashboard featuring year-independent and custom-date filters (including `Since Dec 26, 2025`), artist/album/track detail views, a **Listening Diary** calendar, deep archive search, **drag-and-drop `.db` and Spotify Extended JSON uploaders**, and CSV/JSON exports.

---

## Architecture Overview

- `db.py` — Relational v2 SQLite schema (`listening_events`, `artists`, `albums`, `tracks`, `track_artists`, `album_tracks`, `genres`, `artist_genres_rel`, `podcast_events`, `sync_logs`, `import_jobs`) plus idempotent legacy migration with automatic `.pre_v2.bak` backup.
- `analytics.py` — Timezone-aware analytics engine separating **recorded plays**, **measured listening duration** (from exports), and **track-duration estimates** (from API/legacy records), plus Shannon genre diversity, artist loyalty, album exploration %, rule-based personality scoring, musical evolution, and Listening Diary queries.
- `enrich_metadata.py` — Batched Spotify API enrichment for artist photos, genres, album covers, `total_tracks`, release dates, and 30s audio previews.
- `fetch_data.py` & `spotify_service.pyw` — Incremental Spotify recently-played sync preserving multi-artist credits, IDs, and honest `duration_source` flags.
- `import_spotify_export.py` — Importer for Spotify Extended Streaming History (`Streaming_History_Audio_*.json`) and basic `StreamingHistory*.json` files.
- `app.py` & `static/` — FastAPI backend and frontend application.

---

## Quick Start

```powershell
# 1. Activate virtual environment & install dependencies
.venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. Launch the web platform
.venv\Scripts\python.exe app.py
```

Open **`http://127.0.0.1:8000`** in your browser.

### Uploading Your Database or Extended Export
- Click **`⬆ Upload .db`** in the top bar (or drag & drop `spotify_wrapped.db` under **Search & Data**) to load any SQLite database safely without mutating your original file.
- Drop Spotify Extended Streaming History JSON files (`Streaming_History_Audio_*.json`) under **Search & Data** to merge exact measured `ms_played` durations and older history without duplicates.
- Click **`🎨 Enrich Art`** to fetch and cache artist photos, album covers, and 30s audio previews for your top tracks.

---

## Running the 45-Minute Background Sync on Windows

To run local sync reliably every 45 minutes in the background:

```powershell
# Run in background without a console window
Start-Process .venv\Scripts\pythonw.exe -ArgumentList "spotify_service.pyw"
```

Or register a Windows Scheduled Task so it runs automatically even after reboots:

```powershell
schtasks /Create /SC MINUTE /MO 45 /TN "SpotifyWrappedSync" /TR "`"C:\Users\HP\Desktop\spotify_wrapped\.venv\Scripts\pythonw.exe`" `"C:\Users\HP\Desktop\spotify_wrapped\fetch_data.py`""
```

---

## Running Tests

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```
