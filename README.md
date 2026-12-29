# yt-edu-research

Config-driven, **0-AI-token-first** educational research pipeline, exam-paper analyzer, and web UI for NCERT/CBSE Classes 7–10 (Maths, Science, Physics) — built to power **Frame Sutra (`@motionpadhai`)** content planning and YouTube SEO.

---

## What Is Built Today

### 1. YouTube Competitor & Student-Demand Pipeline (`run_pipeline.py`, `src/`)
- **12 pre-configured tracks** in `config/tracks.yaml` (`class_{7,8,9,10}_{maths,science,physics}`), each stored in its own Git-friendly SQLite DB (`data/dbs/<track_id>.db`, `journal_mode=DELETE`).
- **Channel & video discovery** (`src/discover.py`, `src/videos.py`): Top + similar competitor channels, duration/format buckets, views/day velocity, title patterns, and gap-only chapter discovery (`--chapter`, `--max-quota-units`, `--dry-run`).
- **English + Hinglish comment intelligence** (`src/comments.py`, `src/comment_rules.py`, `src/reclassify.py`): Classifies comments into `missing_or_request`, `liked`, `both`, `other` plus granular sub-tags (`concept_confusion`, `missing_example_or_pyq`, `pacing_too_fast`, `syllabus_mismatch`, etc.).
- **Token-minimal transcripts** (`src/transcripts.py`): Caption-only cascade (InnerTube → `youtube-transcript-api` → `yt-dlp --skip-download`), sliced into chapter/10-min chunks.
- **Zero-quota autocomplete & question mining** (`src/autocomplete.py`, `src/question_miner.py`): Captures real YouTube search-bar queries (`autocomplete.json`) and mines book/question-type demand (`question_research.json`).
- **Canonical chapter taxonomy** (`config/chapters.yaml`, `src/chapter_tagger.py`): Concept-based slugs across old NCERT, rationalised NCERT, and *Ganita Manjari* 2026-27.

### 2. Exam Papers & Blueprints Pipeline (`src/papers_*.py`, `data/papers/`)
- **Strict No-Cropped-Images Policy (`redraw_spec_only`):** Never extracts or saves images from exam PDFs; emits structured redraw specs (`data/papers/redraw_specs.json`).
- **0-token PDF parsing & Marking Scheme pairing:** `pdfplumber` table/layout parser (`src/papers_parser.py`), weighted chapter heatmaps (`data/papers/patterns.json`), and blueprint generator (`src/papers_generator.py`).
- **Targeted AI fallback:** `src/papers_verify_ai.py` runs SHA-256 cached `gemini-flash-lite-latest` only on `needs_review` snippets. Raw PDFs stay in Google Drive (`yt-edu-research-papers`), never in Git.

### 3. SEO Brief & Frame Sutra Playlist Gap Bridge (`src/seo_brief.py`)
- **Zero-quota public playlist sync:** Fetches `@motionpadhai` public playlists and video titles via `yt-dlp` (`data/channel_playlists.json`, bounded concurrency, explicit `fetch_status` & `visibility_scope: "public_only"`).
- **Chapter-indexed `seo_brief.json`:** Auto-generated per track during `export` (`data/exports/<track_id>/seo_brief.json`). Maps covered / partial / missing chapters, prioritized missing formats (`One-Shot`, `Important Qs / PYQ`, `Hard Q / Visual Proof`, `NCERT Solutions`, `Shorts Funnel`), uncovered search queries, competitor supply metrics, exam weightage, and competitor-free tag seeds.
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

# Sync @motionpadhai public playlists & rebuild all track seo_brief.json exports
.venv/bin/python -m src.seo_brief --sync-playlists --all-tracks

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

- **Unified Private + Public Channel Coverage:** Reconcile public-only `seo_brief.json` with authenticated/unlisted catalog coverage (without committing unlisted video data to Git).
- **Complete Class 7 & 8 Maths Taxonomy & Runs:** Add canonical chapter taxonomies in `config/chapters.yaml` and run full collection + SEO briefs for Class 7 & 8 Maths.
- **Class 9 *Ganita Manjari* Part II (Ch 9–14) Expansion:** Add new 2026-27 Part II chapters (*Propositions & Converses*, *Algorithms*, *Sequences*, etc.) for first-mover gap tracking.
- **Scheduled Automated Refresh:** Weekly GitHub Actions workflow to refresh autocomplete, public playlists, and `seo_brief.json` via PR.
- **Clean Diagram Redraw Pipeline:** Render original SVG/Manim diagrams directly from `data/papers/redraw_specs.json`.
- **Closed-Loop YouTube Studio Feedback:** Import CTR, AVD, and Search Terms exports into `SEO & Gaps` to auto-flag underperforming titles/thumbnails for refresh.

---

## Project Guardrails
1. **Branch-and-PR only** — never commit or push directly to `main`.
2. **Strict No-Cropped-Images Policy** — `redraw_spec_only` for all exam papers.
3. **Storage Hygiene** — keep `data/papers/raw/` and `public/app.js` untracked; commit only lightweight JSONs, DBs, and code.
4. **0-Token-First** — always prefer deterministic local tooling before calling any LLM.
