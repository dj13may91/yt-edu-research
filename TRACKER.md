# yt-edu-research — Plan & Workstream Tracker

> Independent review run using `pro` subagent tier (Claude Opus is not selectable as a subagent model in this environment).
>
> **Branch Protection:** Default branch is `main` (not `master`). GitHub server-side Branch Protection and Rulesets returned `403` because `dj13may91/yt-edu-research` is a private repository on a free GitHub plan. Local `.githooks/` (`core.hooksPath=.githooks`), `run_pipeline.py:git_sync()` guards, and `.github/workflows/ci.yml` enforce branch-and-merge workflow until GitHub Pro or a public repo is enabled.

## Rules for Every Workstream
1. **One branch per workstream:** Never commit or push directly to `main` or `master`.
2. **Preserve history:** Merge via PR merge commit or `git merge --no-ff`.
3. **No binary DB merge conflicts:** Code PRs must not mutate `data/dbs/*.db`. Run data-mutating commands serially on a dedicated `data/...` branch or post-merge.
4. **Tests required:** Run `python3 -m unittest discover -s tests -v` before merging.
5. **Update this tracker** as each workstream changes status.

## Workstreams

| ID | Workstream | Branch | DB Impact | Model | Status | Notes |
|---|---|---|---|---|---|---|
| **WS-1** | Branch guardrails (`.githooks`), CI workflow, `git_sync()` safety, `TRACKER.md` | `chore/ws-1-guardrails-and-tracker` | None | `inherit` | `done` | Hooks enabled (`core.hooksPath=.githooks`), CI added, `git_sync` hardened |
| **WS-2** | Comment sub-tags (`pacing_too_fast`/`pacing_too_slow`, `syllabus_mismatch`, `derive_request_subtags`, `--subtag` in `query_db.py`, 0-quota `--reclassify-comments`) | `feat/ws-2-comment-subtags` | Code PR: none | `flash` | `done` | Reuses existing `comments.matched_signals`; added `src/reclassify.py` & `?mode=ro` in `query_db.py` |
| **WS-3** | SQLite `PRAGMA user_version` migration runner + derived query metrics (`views_per_day`, `duration_bucket`, `thumbnail_url`, `?mode=ro`) | `feat/ws-3-migrations-and-metrics` | Code PR: none | `inherit` / `flash` | `done` | v1 `video_chapters` migration tested on real DB copy; `--videos` + `--sort` added |
| **WS-4** | Caption gap retry (`hi-IN` in `transcript_langs`, `--retry-no-captions` targeted filter) | `feat/ws-4-caption-retry` | Code PR: none (post-merge `class_9_maths.db`) | `flash` | `done` | Targets 32 `no_captions` videos in Class 9 |
| **WS-5** | Chapter taxonomy (`config/chapters.yaml` for `class_9_maths` + `class_10_maths`), `video_chapters` table, 0-quota tagger, `query_db.py --coverage` | `feat/ws-5-chapter-taxonomy` | Code PR: none (post-merge tagging) | `inherit` / `flash` | `done` | Canonical concept slugs + edition mapping |
| **WS-6** | Zero-quota YouTube autocomplete capture -> `data/exports/<track>/autocomplete.json` | `feat/ws-6-autocomplete` | Exports JSON only | `flash` | `done` | Diffable output, no binary DB churn |
| **WS-7** | Gap-only chapter discovery (`--chapter`, `--max-quota-units`, `--dry-run`) + `seed_channels` curation | `feat/ws-7-gap-discovery` | Code PR: none | `inherit` | `done` | Chapter query loader, quota budget cap, and `--dry-run` preview added |
| **WS-8** | `class_10_physics` track execution *(deferred until Physics is next)* | `data/ws-8-class-10-physics` | Post-merge `class_10_physics.db` | `flash_lite` | `deferred` | Hold until Physics ships |
| **WS-9** | Past/sample papers Phase 1 (`config/paper_sources.yaml`, `src/papers_fetcher.py`, `src/papers_parser.py`, `data/papers/manifest.json`) | `feat/ws-9-papers-phase-1` | JSON manifest only (`data/papers/raw/` gitignored) | `inherit` | `done` | 200 Tier-A PDFs discovered; strict `redraw_spec_only` policy |
| **WS-10** | Past/sample papers Phase 2 (`pdfplumber` table parser, MS pairing, `src/papers_verify_ai.py`, `data/papers/blueprints.json`) | `feat/ws-10-papers-phase-2` | JSON blueprints only | `inherit` | `done` | Maths Std & Basic SQPs verified 38/38 Qs = 80/80 marks (0 AI tokens); Drive folder created |
| **WS-11** | Close stale PR #18 + README/TRACKER handle cleanup (`@framesutrastudy`) | `chore/docs-cleanup-framesutra` | None | `inherit` | `done` | PR #18 closed; PR #22 merged (`100/100`) |
| **WS-12** | Class 7 & 8 Maths canonical chapter taxonomies (`config/chapters.yaml`) + tagging + autocomplete + `seo_brief.json` | `feat/class-7-8-maths-taxonomy` | `class_7_maths.db`, `class_8_maths.db` + JSON exports | `inherit` | `done` | PR #23 merged (`100/100`); 13 chapters each + 44 recommendations |
| **WS-13** | *Ganita Manjari* Part II (Ch 9–14) gap discovery on `class_9_maths` + `seo_brief.json` refresh | `data/class-9-ganita-manjari-part2-gaps` | `class_9_maths.db` + exports | `inherit` | `done` | PR #24 merged (`94.8/100`); all 14/14 chapters researched (0 API quota) |
| **WS-14** | Unified Private+Public channel coverage (gitignored local catalog) + YouTube Studio CTR/AVD feedback pipeline | `feat/private-coverage-and-studio-feedback` | JSON exports only (`data/private/` gitignored) | `inherit` | `done` | PR #25 merged (`100/100`); privacy-safe aggregate reconciliation + Studio CSV loop |
| **WS-15** | Clean SVG/Manim diagram redraw pipeline (`src/papers_redraw.py`) + weekly GitHub Actions refresh workflow | `feat/diagram-redraw-and-weekly-refresh` | Generated SVGs/manifest + workflow | `inherit` | `done` | 51 original SVGs rendered (`redraw_spec_only`, 0 AI tokens) + weekly Actions PR workflow |

## Execution Log
- `2026-12-25`: Independent plan review completed (`pro`). Created `TRACKER.md`.
- `2026-12-25`: Completed `WS-1` (`chore/ws-1-guardrails-and-tracker`) — `.githooks`, CI workflow, `git_sync()` guardrails, `upsert_track()` diff-avoidance. All 8 unit tests passing.
- `2026-12-25`: Completed `WS-2` (`feat/ws-2-comment-subtags`) — split `pacing` into `pacing_too_fast`/`pacing_too_slow`, added `syllabus_mismatch`, `derive_request_subtags()`, `query_db.py` (`?mode=ro`, `request_subtags`, `--subtag`, `--subtag-breakdown`), `src/reclassify.py`, and `--reclassify-comments`. All 12 unit tests passing.
- `2026-12-25`: Completed `WS-3` (`feat/ws-3-migrations-and-metrics`) — `PRAGMA user_version` migration runner (v1 `video_chapters` sidecar table) and derived query metrics (`--videos`, `--sort`, `views_per_day`, `duration_bucket`, `thumbnail_url`, `title_patterns`). All 14 unit tests passing.
- `2026-12-25`: Completed `WS-4` (`feat/ws-4-caption-retry`) — added `hi-IN` to `transcript_langs` across all 5 tracks, `ResearchDB.get_video_ids_by_transcript_status()`, `retry_no_captions` filter in `run_transcripts()`, and `--retry-no-captions` CLI flag. All 15 unit tests passing.
- `2026-12-25`: Completed `WS-5` (`feat/ws-5-chapter-taxonomy`) — added canonical chapter taxonomy (`config/chapters.yaml` for `class_9_maths` and `class_10_maths`), zero-quota `src/chapter_tagger.py` populating `video_chapters` (preserving `manual` rows), and `query_db.py --coverage`. All 16 unit tests passing.
- `2026-12-25`: Completed `WS-6` (`feat/ws-6-autocomplete`) — added zero-quota `src/autocomplete.py` (`parse_suggest_payload`, `fetch_suggestions`, `capture_track_autocomplete`, Hinglish/exam modifiers, `--dry-run`, `--limit-chapters`, `--sleep-sec`) exporting diffable `data/exports/<track>/autocomplete.json`. All 18 unit tests passing.
- `2026-12-26`: Completed `WS-9` & `WS-10` (`feat/ws-10-papers-phase-2`) — Tier-A paper discovery (200 verified links), `pdfplumber` table/layout parser (38/38 Qs, 80/80 marks verified on `MathsStandard-SQP.pdf` at 0 AI tokens), strict `redraw_spec_only` policy, official MS pairing, and cached single-key Gemini Flash-Lite fallback (`src/papers_verify_ai.py`).
- `2026-12-31`: Merged PR #19 (`seo_brief.py` + `SEO & Gaps` tab), PR #20 (`class_9_maths` *Ganita Manjari* 14-chapter taxonomy + `@framesutrastudy` handle), and PR #21 (autocomplete for all 14 Class 9 chapters). Closed stale PR #18.
- `2026-12-31`: Completed `WS-11`..`WS-15` (PRs #22–#26): docs/handle cleanup, Class 7 & 8 Maths taxonomies + SEO briefs, *Ganita Manjari* Part II 0-quota gap discovery, privacy-safe private/unlisted coverage + Studio CTR/AVD feedback loop, clean SVG/Manim diagram redraw pipeline (51 SVGs), and weekly GitHub Actions refresh workflow.
