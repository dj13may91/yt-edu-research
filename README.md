# yt-edu-research

Config-driven, **0-AI-token** Python pipeline that collects structured YouTube educational research data into per-track, Git-friendly SQLite databases (`data/dbs/<track_id>.db`).

## What It Collects
1. **Top + similar competitor channels** for any grade/subject track (with optional `seed_channels` pinned in `config/tracks.yaml`).
2. **Video metadata** (views, likes, duration including 1–3+ hour lectures, tags, descriptions).
3. **Top 50 comments per video**, deterministically tagged (English + Hinglish rules) as `missing_or_request`, `liked`, `both`, or `other`.
4. **Token-minimal transcripts** (never downloads video/audio) deduplicated and sliced into description chapters or 10-minute chunks (`transcript_chapters`).
5. **Compact exports** in `data/exports/<track_id>/` (`summary.md` and `dataset_index.json`).

## Quick Start
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Run full pipeline for Class 9 Maths and sync DB + code to GitHub
.venv/bin/python run_pipeline.py --track class_9_maths --git-sync

# Run other pre-configured tracks (each writes to data/dbs/<track>.db)
.venv/bin/python run_pipeline.py --track class_10_maths --git-sync
.venv/bin/python run_pipeline.py --track class_10_physics --git-sync

# Zero-quota mode (auto-activates if YouTube Data API quota is exhausted)
.venv/bin/python run_pipeline.py --track class_9_maths --stages videos,comments,transcripts,export --no-api --git-sync
```

## Authentication
Supports either OAuth Bearer tokens (checked in order: `YOUTUBE_CH3_TOKEN`, `YOUTUBE_ACCESS_TOKEN`, `YOUTUBE_ACCESS_TOKEN2`, `YOUTUBE_MOTIONPADHAI_TOKEN`, `YOUTUBE_OWN_ACCESS_TOKEN`) or `YOUTUBE_API_KEY`. Expired/quota-exceeded credentials rotate automatically, with `yt-dlp` fallback for videos & comments.

## Adding a New Track
Add a new block under `tracks:` in `config/tracks.yaml` with `queries`, `seed_channels`, `grade_patterns`, `subject_patterns`, `other_grade_patterns`, and limits, then run `run_pipeline.py --track <your_track>`.

## Low-Token Querying (For Final AI Analysis)
```bash
.venv/bin/python query_db.py --track class_9_maths --channels
.venv/bin/python query_db.py --track class_9_maths --similar-channels
.venv/bin/python query_db.py --track class_9_maths --top-requests --limit 30
.venv/bin/python query_db.py --track class_9_maths --top-liked --limit 30
.venv/bin/python query_db.py --track class_9_maths --video <VIDEO_ID> --chapters
.venv/bin/python query_db.py --track class_9_maths --chapter <VIDEO_ID> 0
```

## SQLite Schema (`data/dbs/<track_id>.db`)
Uses `PRAGMA journal_mode=DELETE` so the entire database stays in one file safe for Git sync:
- `tracks`, `channels`, `track_channels` (`role`: `'top'` / `'similar'`)
- `videos`, `comments`, `transcripts`, `transcript_chapters`, `pipeline_runs`

## Transcript Fetch Cascade
1. YouTube InnerTube `ANDROID` captions endpoint (no video download)
2. `youtube-transcript-api` fallback
3. `yt-dlp --skip-download` subtitle-only fallback

## Tests
```bash
.venv/bin/python -m unittest discover -s tests -v
```
