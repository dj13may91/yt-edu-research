---
description: Project guardrails for yt-edu-research (branch workflow, strict redraw-only copyright policy, Drive storage, and 0-token-first AI usage).
---

# yt-edu-research Rules

1. **Branch-and-PR only.** Never commit or push directly to `main`. Run unit tests (`python3 -m unittest discover -s tests -v`, or with `uv run --with pyyaml --with requests --with yt-dlp --with youtube-transcript-api` if no `.venv` is active) before merging.
2. **Strict No-Cropped-Images Policy.** Never extract, save, crop, or embed images from source exam PDFs. Emit structured redraw specs only (`allow_cropped_images: false`, `diagram_mode: redraw_spec_only`) so original diagrams can be redrawn cleanly.
3. **Git & Google Drive Storage Hygiene.** Never commit raw PDF binaries to Git (`data/papers/raw/` stays in `.gitignore` and `.gcloudignore`). Store raw PDFs in Google Drive folder `yt-edu-research-papers` and commit only lightweight JSON manifests, blueprints, and pattern summaries.
4. **0-Token-First Verification & Extraction.** Always prefer deterministic local tooling (`pdfplumber`, checksums, official Marking Scheme pairing, `SymPy`, `config/chapters.yaml`) before any LLM. Only call `src/papers_verify_ai.py` (`GEMINI_API_KEY`, `models/gemini-flash-lite-latest`, SHA-256 cached) on individual `needs_review` snippets — never whole PDFs.
