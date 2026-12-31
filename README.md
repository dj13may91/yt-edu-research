# yt-edu-research

Config-driven, **0-AI-token-first** educational research pipeline, exam-paper analyzer, and web UI for NCERT/CBSE Classes 7–10 (Maths, Science, Physics) — built to power **Frame Sutra (`@framesutrastudy`)** content planning and YouTube SEO.

---

## What Is Built Today

### 1. YouTube Competitor & Student-Demand Pipeline (`run_pipeline.py`, `src/`)
- **12 pre-configured tracks** in `config/tracks.yaml` (`class_{7,8,9,10}_{maths,science,physics}`), each stored in its own Git-friendly SQLite DB (`data/dbs/<track_id>.db`, `journal_mode=DELETE`).
- **Channel & video discovery** (`src/discover.py`, `src/videos.py`): Top + similar competitor channels, duration/format buckets, views/day velocity, title patterns, and gap-only chapter discovery (`--chapter`, `--max-quota-units`, `--dry-run`).
- **English + Hinglish comment intelligence** (`src/comments.py`, `src/comment_rules.py`, `src/reclassify.py`): Classifies comments into `missing_or_request`, `liked`, `both`, `other` plus granular sub-tags (`concept_confusion`, `missing_example_or_pyq`, `pacing_too_fast`, `syllabus_mismatch`, etc.).
- **Token-minimal transcripts** (`src/transcripts.py`): Caption-only cascade (InnerTube → `youtube-transcript-api` → `yt-dlp --skip-download`), sliced into chapter/10-min chunks.
- **Zero-quota autocomplete & question mining** (`src/autocomplete.py`, `src/question_miner.py`): Captures real YouTube search-bar queries (`autocomplete.json`) and mines book/question-type demand (`question_research.json`).
- **Canonical chapter taxonomy** (`config/chapters.yaml`, `src/chapter_tagger.py`): Concept-based slugs across old NCERT, rationalised NCERT, and full 14-chapter *Ganita Manjari* 2026-27 (Part I & II, Ch 1–14) for Class 9 Maths.

### 2. Exam Papers & Blueprints Pipeline (`src/papers_*.py`, `data/papers/`)
- **Strict No-Cropped-Images Policy (`redraw_spec_only`):** Never extracts or saves images from exam PDFs; emits structured redraw specs (`data/papers/redraw_specs.json`) and renders clean original SVG & Manim stubs (`src/papers_redraw.py` → `data/papers/redrawn_svgs/`, `data/papers/redraw_manifest.json`).
- **0-token PDF parsing & Marking Scheme pairing:** `pdfplumber` table/layout parser (`src/papers_parser.py`), weighted chapter heatmaps (`data/papers/patterns.json`), and blueprint generator (`src/papers_generator.py`).
- **Targeted AI fallback:** `src/papers_verify_ai.py` runs SHA-256 cached `gemini-flash-lite-latest` only on `needs_review` snippets. Raw PDFs stay in Google Drive (`yt-edu-research-papers`), never in Git.

### 3. SEO Brief, Private Coverage & YouTube Studio Loop (`src/seo_brief.py`, `src/channel_private.py`, `src/studio_feedback.py`)
- **Zero-quota public playlist sync:** Fetches `@framesutrastudy` public playlists and video titles via `yt-dlp` (`data/channel_playlists.json`, bounded concurrency, explicit `fetch_status` & `visibility_scope: "public_only"`).
- **Privacy-safe Private + Public coverage reconciliation (`src/channel_private.py`):** Syncs authenticated unlisted/private uploads strictly to gitignored `data/private/channel_catalog.local.json` (`0600`) and folds only aggregate chapter counts & format booleans into `seo_brief.json`.
- **Closed-loop YouTube Studio feedback (`src/studio_feedback.py`):** Deterministic 0-token CSV importer for CTR, AVD, Impressions, and Search Terms; flags underperforming titles/thumbnails and feeds refresh actions into `seo_brief.json` and `GET /api/tracks/:trackId`.
- **Chapter-indexed `seo_brief.json`:** Auto-generated per track across Classes 7–10 Maths/Science/Physics, plus a **weekly GitHub Actions refresh** (`.github/workflows/weekly-refresh.yml`) that opens automated PRs with fresh autocomplete, playlists, and SEO briefs.
- **Direct `youtube-seo-optimizer` integration:** Pulled automatically via `gh api` (or raw GitHub URL / local checkout) to enrich titles, descriptions, tags, and launch quiz comments.

### 4. Researcher Web UI (`server.js`, `web/src/app.js`, `public/`)
- Express + Firebase (Auth + Firestore notes/settings) + offline-first `localStorage` checklist.
- Tabs: **Analysis**, **SEO & Gaps** (playlist coverage matrix, copyable tags/JSON/`gh api` pull command, Mark Planned tracker), **Papers**, **My Notes**, **Channels**, and **Settings**.
- Lightweight JSON API: `GET /api/tracks`, `GET /api/tracks/:trackId`, `GET /api/tracks/:trackId/seo-brief[?chapter=<slug_or_no>]`, `GET /api/papers`.

---

## Quick Start

```bash
# Python environment (or use `uv run --with-requirements requirements.txt ...`)
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Run research pipeline for a track (0-quota fallback auto-activates if API quota is exhausted)
.venv/bin/python run_pipeline.py --track class_9_maths --git-sync

# Sync @framesutrastudy public playlists & rebuild all track seo_brief.json exports
.venv/bin/python -m src.seo_brief --sync-playlists --all-tracks

# Optional: import YouTube Studio CTR/AVD CSV exports into a track
.venv/bin/python -m src.studio_feedback --track class_9_maths --content-csv "Table data.csv" --rebuild-seo-brief

# Render clean original SVGs from redraw_specs.json (0 AI tokens)
.venv/bin/python -m src.papers_redraw

# Low-token SQLite queries
.venv/bin/python query_db.py --track class_9_maths --coverage
.venv/bin/python query_db.py --track class_9_maths --top-requests --limit 25

# Build & run Web UI
npm install && npm run build && npm start

# Run full unit test suite
.venv/bin/python -m unittest discover -s tests -v
```

---

## Planned / Upcoming Features

- **UI Surfacing for Studio Feedback & Redrawn SVGs:** Render `studio_feedback` CTR/AVD alert badges inside the `SEO & Gaps` tab and preview `data/papers/redrawn_svgs/*.svg` inside the `Papers` tab.
- **Science & Physics Deep Autocomplete + Question Refresh:** Extend weekly refresh coverage to Class 7–10 Science & Physics tracks once Maths production cadence stabilizes.

---

## Project Guardrails
1. **Branch-and-PR only** — never commit or push directly to `main`.
2. **Strict No-Cropped-Images Policy** — `redraw_spec_only` for all exam papers.
3. **Storage Hygiene** — keep `data/papers/raw/` and `public/app.js` untracked; commit only lightweight JSONs, DBs, and code.
4. **0-Token-First** — always prefer deterministic local tooling before calling any LLM.
