"""Deterministic 0-token Clean SVG & Manim Diagram Redraw Pipeline.

Strict Copyright Guardrail:
- NEVER extracts, crops, or embeds source exam PDF images.
- Refuses any spec where `allow_cropped_images` is True or `diagram_mode != "redraw_spec_only"`.
- Renders clean, original, vector SVG diagrams (and optional Manim Community `.py` scene stubs)
  solely from structured metadata in `data/papers/redraw_specs.json`.
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from html import escape
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.db import utc_now

logger = logging.getLogger(__name__)

SAFE_SPEC_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,120}$")


def _validate_spec(spec: Dict[str, Any]) -> str:
    """Enforce redraw_spec_only copyright policy and safe filesystem spec_id."""
    if spec.get("allow_cropped_images") is not False:
        raise ValueError(f"Refusing spec {spec.get('spec_id')!r}: allow_cropped_images must be False")
    if spec.get("diagram_mode") != "redraw_spec_only":
        raise ValueError(f"Refusing spec {spec.get('spec_id')!r}: diagram_mode must be 'redraw_spec_only'")
    spec_id = str(spec.get("spec_id") or "").strip()
    if not SAFE_SPEC_ID_RE.match(spec_id):
        raise ValueError(f"Unsafe or invalid spec_id: {spec_id!r}")
    return spec_id


def _svg_shell(title: str, subtitle: str, body: str, width: int = 480, height: int = 300) -> str:
    safe_title = escape(title, quote=True)
    safe_sub = escape(subtitle, quote=True)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
        f'width="{width}" height="{height}" role="img" aria-label="{safe_title}">\n'
        f'  <title>{safe_title}</title>\n'
        f'  <defs>\n'
        f'    <marker id="arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">\n'
        f'      <path d="M 0 1 L 10 5 L 0 9 z" fill="#1e293b"/>\n'
        f'    </marker>\n'
        f'    <marker id="arrow-accent" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">\n'
        f'      <path d="M 0 1 L 10 5 L 0 9 z" fill="#2563eb"/>\n'
        f'    </marker>\n'
        f'  </defs>\n'
        f'  <rect x="0" y="0" width="{width}" height="{height}" rx="12" fill="#f8fafc" stroke="#cbd5e1" stroke-width="1.5"/>\n'
        f'  <text x="20" y="28" font-family="system-ui, -apple-system, sans-serif" font-size="13" font-weight="700" fill="#0f172a">{safe_title}</text>\n'
        f'  <text x="20" y="45" font-family="system-ui, -apple-system, sans-serif" font-size="11" fill="#475569">{safe_sub}</text>\n'
        f'{body}\n'
        f'  <text x="{width - 14}" y="{height - 10}" text-anchor="end" font-family="system-ui, sans-serif" font-size="9" fill="#94a3b8">Original vector redraw · Frame Sutra</text>\n'
        f'</svg>\n'
    )


def _body_circle_geometry() -> str:
    return (
        '  <circle cx="210" cy="165" r="78" fill="none" stroke="#0f172a" stroke-width="2.2"/>\n'
        '  <circle cx="210" cy="165" r="3" fill="#0f172a"/>\n'
        '  <text x="198" y="160" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">O</text>\n'
        '  <line x1="210" y1="165" x2="288" y2="165" stroke="#2563eb" stroke-width="1.8" stroke-dasharray="5,4"/>\n'
        '  <line x1="288" y1="78" x2="288" y2="255" stroke="#0f172a" stroke-width="2.2"/>\n'
        '  <rect x="276" y="153" width="12" height="12" fill="none" stroke="#2563eb" stroke-width="1.5"/>\n'
        '  <line x1="152" y1="112" x2="268" y2="112" stroke="#0f172a" stroke-width="1.8"/>\n'
        '  <circle cx="288" cy="165" r="3" fill="#2563eb"/>\n'
        '  <text x="296" y="169" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">P</text>\n'
        '  <text x="296" y="92" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">T</text>\n'
        '  <text x="138" y="114" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">A</text>\n'
        '  <text x="274" y="114" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">B</text>\n'
        '  <text x="242" y="182" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#2563eb">r</text>'
    )


def _body_triangle_geometry() -> str:
    return (
        '  <polygon points="120,235 360,235 200,90" fill="rgba(37,99,235,0.06)" stroke="#0f172a" stroke-width="2.2"/>\n'
        '  <line x1="200" y1="90" x2="200" y2="235" stroke="#2563eb" stroke-width="1.6" stroke-dasharray="5,4"/>\n'
        '  <rect x="200" y="223" width="12" height="12" fill="none" stroke="#2563eb" stroke-width="1.5"/>\n'
        '  <path d="M 148 235 A 28 28 0 0 0 140 216" fill="none" stroke="#dc2626" stroke-width="1.8"/>\n'
        '  <text x="155" y="228" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#dc2626">θ</text>\n'
        '  <text x="195" y="80" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">A</text>\n'
        '  <text x="104" y="242" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">B</text>\n'
        '  <text x="366" y="242" font-family="Georgia, serif" font-style="italic" font-size="14" font-weight="700" fill="#0f172a">C</text>\n'
        '  <text x="195" y="253" font-family="Georgia, serif" font-style="italic" font-size="13" fill="#2563eb">D</text>'
    )


def _body_coordinate_graph() -> str:
    return (
        '  <g stroke="#e2e8f0" stroke-width="1">\n'
        '    <line x1="120" y1="75" x2="120" y2="255"/><line x1="180" y1="75" x2="180" y2="255"/>\n'
        '    <line x1="300" y1="75" x2="300" y2="255"/><line x1="360" y1="75" x2="360" y2="255"/>\n'
        '    <line x1="90" y1="105" x2="390" y2="105"/><line x1="90" y1="135" x2="390" y2="135"/>\n'
        '    <line x1="90" y1="195" x2="390" y2="195"/><line x1="90" y1="225" x2="390" y2="225"/>\n'
        '  </g>\n'
        '  <line x1="80" y1="165" x2="405" y2="165" stroke="#0f172a" stroke-width="1.8" marker-end="url(#arrow)"/>\n'
        '  <line x1="240" y1="262" x2="240" y2="68" stroke="#0f172a" stroke-width="1.8" marker-end="url(#arrow)"/>\n'
        '  <line x1="135" y1="230" x2="355" y2="95" stroke="#2563eb" stroke-width="2.2"/>\n'
        '  <circle cx="180" cy="202" r="4" fill="#dc2626"/>\n'
        '  <circle cx="300" cy="129" r="4" fill="#dc2626"/>\n'
        '  <text x="410" y="169" font-family="Georgia, serif" font-style="italic" font-size="13" fill="#0f172a">X</text>\n'
        '  <text x="246" y="74" font-family="Georgia, serif" font-style="italic" font-size="13" fill="#0f172a">Y</text>\n'
        '  <text x="246" y="180" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#475569">O</text>\n'
        '  <text x="155" y="196" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#0f172a">A(x₁, y₁)</text>\n'
        '  <text x="308" y="126" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#0f172a">B(x₂, y₂)</text>'
    )


def _body_ray_diagram() -> str:
    return (
        '  <line x1="40" y1="168" x2="440" y2="168" stroke="#475569" stroke-width="1.5" stroke-dasharray="6,4"/>\n'
        '  <path d="M 240 82 Q 258 168 240 254 Q 222 168 240 82 Z" fill="rgba(14,165,233,0.14)" stroke="#0284c7" stroke-width="2"/>\n'
        '  <line x1="120" y1="168" x2="120" y2="112" stroke="#0f172a" stroke-width="2.4" marker-end="url(#arrow)"/>\n'
        '  <line x1="120" y1="112" x2="240" y2="112" stroke="#dc2626" stroke-width="1.8" marker-end="url(#arrow-accent)"/>\n'
        '  <line x1="240" y1="112" x2="365" y2="218" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arrow-accent)"/>\n'
        '  <line x1="120" y1="112" x2="365" y2="218" stroke="#2563eb" stroke-width="1.6" stroke-dasharray="4,3"/>\n'
        '  <line x1="360" y1="168" x2="360" y2="215" stroke="#0f172a" stroke-width="2.2" marker-end="url(#arrow)"/>\n'
        '  <circle cx="180" cy="168" r="3" fill="#0f172a"/><text x="174" y="185" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#0f172a">F₁</text>\n'
        '  <circle cx="300" cy="168" r="3" fill="#0f172a"/><text x="294" y="185" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#0f172a">F₂</text>\n'
        '  <text x="106" y="106" font-family="Georgia, serif" font-style="italic" font-size="13" font-weight="700" fill="#0f172a">A</text>\n'
        '  <text x="106" y="184" font-family="Georgia, serif" font-style="italic" font-size="13" font-weight="700" fill="#0f172a">B</text>\n'
        '  <text x="368" y="222" font-family="Georgia, serif" font-style="italic" font-size="13" font-weight="700" fill="#0f172a">A\'</text>\n'
        '  <text x="366" y="160" font-family="Georgia, serif" font-style="italic" font-size="13" font-weight="700" fill="#0f172a">B\'</text>'
    )


def _body_circuit() -> str:
    return (
        '  <polyline points="105,120 105,95 165,95" fill="none" stroke="#0f172a" stroke-width="2"/>\n'
        '  <polyline points="165,95 173,83 185,107 197,83 209,107 221,83 229,95" fill="none" stroke="#0f172a" stroke-width="2"/>\n'
        '  <line x1="229" y1="95" x2="275" y2="95" stroke="#0f172a" stroke-width="2"/>\n'
        '  <polyline points="275,95 283,83 295,107 307,83 319,107 331,83 339,95" fill="none" stroke="#0f172a" stroke-width="2"/>\n'
        '  <polyline points="339,95 385,95 385,230 105,230 105,180" fill="none" stroke="#0f172a" stroke-width="2"/>\n'
        '  <line x1="90" y1="142" x2="120" y2="142" stroke="#0f172a" stroke-width="2.4"/>\n'
        '  <line x1="97" y1="156" x2="113" y2="156" stroke="#0f172a" stroke-width="3.6"/>\n'
        '  <line x1="105" y1="120" x2="105" y2="142" stroke="#0f172a" stroke-width="2"/>\n'
        '  <line x1="105" y1="156" x2="105" y2="180" stroke="#0f172a" stroke-width="2"/>\n'
        '  <circle cx="245" cy="230" r="16" fill="#f8fafc" stroke="#2563eb" stroke-width="2"/>\n'
        '  <text x="245" y="235" text-anchor="middle" font-family="system-ui, sans-serif" font-size="13" font-weight="700" fill="#2563eb">A</text>\n'
        '  <text x="197" y="75" text-anchor="middle" font-family="Georgia, serif" font-style="italic" font-size="13" fill="#0f172a">R₁</text>\n'
        '  <text x="307" y="75" text-anchor="middle" font-family="Georgia, serif" font-style="italic" font-size="13" fill="#0f172a">R₂</text>\n'
        '  <text x="78" y="138" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#dc2626">+</text>\n'
        '  <text x="80" y="164" font-family="system-ui, sans-serif" font-size="14" font-weight="700" fill="#0f172a">−</text>\n'
        '  <line x1="130" y1="84" x2="158" y2="84" stroke="#2563eb" stroke-width="1.8" marker-end="url(#arrow-accent)"/>\n'
        '  <text x="144" y="78" text-anchor="middle" font-family="Georgia, serif" font-style="italic" font-size="12" fill="#2563eb">I</text>'
    )


def _body_table(spec: Dict[str, Any]) -> str:
    chap = escape(str(spec.get("chapter_slug") or "data").replace("_", " ").title())
    return (
        '  <rect x="65" y="82" width="350" height="165" rx="6" fill="#ffffff" stroke="#94a3b8" stroke-width="1.5"/>\n'
        '  <rect x="65" y="82" width="350" height="34" rx="6" fill="#e2e8f0"/>\n'
        '  <line x1="185" y1="82" x2="185" y2="247" stroke="#cbd5e1" stroke-width="1.2"/>\n'
        '  <line x1="300" y1="82" x2="300" y2="247" stroke="#cbd5e1" stroke-width="1.2"/>\n'
        '  <line x1="65" y1="148" x2="415" y2="148" stroke="#e2e8f0" stroke-width="1.2"/>\n'
        '  <line x1="65" y1="181" x2="415" y2="181" stroke="#e2e8f0" stroke-width="1.2"/>\n'
        '  <line x1="65" y1="214" x2="415" y2="214" stroke="#e2e8f0" stroke-width="1.2"/>\n'
        '  <text x="125" y="104" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Parameter</text>\n'
        '  <text x="242" y="104" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Observation</text>\n'
        '  <text x="357" y="104" text-anchor="middle" font-family="system-ui, sans-serif" font-size="12" font-weight="700" fill="#0f172a">Value</text>\n'
        f'  <text x="125" y="136" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#334155">{chap}</text>\n'
        '  <text x="242" y="136" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#334155">Case 1</text>\n'
        '  <text x="357" y="136" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#2563eb">x₁</text>\n'
        '  <text x="125" y="169" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#334155">Interval 2</text>\n'
        '  <text x="242" y="169" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#334155">Case 2</text>\n'
        '  <text x="357" y="169" text-anchor="middle" font-family="system-ui, sans-serif" font-size="11" fill="#2563eb">x₂</text>'
    )


def render_svg_from_spec(spec: Dict[str, Any]) -> str:
    """Deterministically render a clean, copyright-free SVG from a redraw spec dict."""
    _validate_spec(spec)
    dtypes = [str(d).lower() for d in (spec.get("diagram_types") or [])]
    chapter = str(spec.get("chapter_slug") or "unmapped").lower()
    cls_num = spec.get("class")
    subject = str(spec.get("subject") or "").title()
    q_num = spec.get("q_num")
    marks = spec.get("marks")
    year = spec.get("academic_year") or ""

    title = f"Class {cls_num} {subject} · Q{q_num} ({marks}M)" if cls_num and q_num else str(spec.get("spec_id"))
    primary_type = dtypes[0] if dtypes else "geometry_figure"
    subtitle = f"{year} · {chapter.replace('_', ' ').title()} · {primary_type.replace('_', ' ')}"

    if "ray_diagram" in dtypes:
        body = _body_ray_diagram()
    elif "circuit" in dtypes:
        body = _body_circuit()
    elif "graph" in dtypes or chapter == "coordinate_geometry":
        body = _body_coordinate_graph()
    elif "table" in dtypes:
        body = _body_table(spec)
    elif chapter == "circles":
        body = _body_circle_geometry()
    else:
        body = _body_triangle_geometry()

    return _svg_shell(title, subtitle, body)


def render_manim_stub_from_spec(spec: Dict[str, Any]) -> str:
    """Generate a clean Manim Community scene stub from a redraw spec (0 AI tokens)."""
    spec_id = _validate_spec(spec)
    class_name = "Redraw_" + re.sub(r"[^A-Za-z0-9]", "_", spec_id)
    dtypes = ", ".join(str(d) for d in (spec.get("diagram_types") or ["geometry_figure"]))
    chapter = str(spec.get("chapter_slug") or "unmapped")
    guidance = " | ".join(str(g) for g in (spec.get("redraw_guidance") or []))
    label_text = f"Q{spec.get('q_num')} ({chapter})"
    return (
        '"""Original Manim Community scene stub generated from redraw_spec_only metadata."""\n\n'
        "from manim import *\n\n\n"
        f"class {class_name}(Scene):\n"
        f'    """Spec: {spec_id} | Chapter: {chapter} | Types: {dtypes}"""\n\n'
        "    def construct(self):\n"
        f"        title = Text({label_text!r}, font_size=28).to_edge(UP)\n"
        f"        note = Text({dtypes!r}, font_size=20, color=BLUE).next_to(title, DOWN)\n"
        f"        # Guidance: {guidance}\n"
        "        self.play(Write(title), FadeIn(note))\n"
        "        self.wait(1)\n"
    )


def build_redraw_assets(
    specs_path: str | Path = "data/papers/redraw_specs.json",
    svg_out_dir: str | Path = "data/papers/redrawn_svgs",
    manifest_out_path: str | Path = "data/papers/redraw_manifest.json",
    manim_out_dir: Optional[str | Path] = None,
    limit: Optional[int] = None,
) -> Dict[str, Any]:
    """Batch-render clean original SVGs (and optional Manim stubs) for all redraw_spec_only entries."""
    specs_file = Path(specs_path)
    raw = json.loads(specs_file.read_text(encoding="utf-8"))
    specs: List[Dict[str, Any]] = list(raw.get("specs") or [])
    if limit is not None and limit > 0:
        specs = specs[:limit]

    out_dir = Path(svg_out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manim_dir = Path(manim_out_dir) if manim_out_dir else None
    if manim_dir:
        manim_dir.mkdir(parents=True, exist_ok=True)

    rendered: List[Dict[str, Any]] = []
    counts_by_type: Dict[str, int] = {}

    for spec in specs:
        spec_id = _validate_spec(spec)
        svg_text = render_svg_from_spec(spec)
        svg_file = out_dir / f"{spec_id}.svg"
        svg_file.write_text(svg_text, encoding="utf-8")

        manim_rel: Optional[str] = None
        if manim_dir:
            py_file = manim_dir / f"{spec_id}.py"
            py_file.write_text(render_manim_stub_from_spec(spec), encoding="utf-8")
            manim_rel = str(py_file)

        primary = (spec.get("diagram_types") or ["geometry_figure"])[0]
        counts_by_type[primary] = counts_by_type.get(primary, 0) + 1
        rendered.append(
            {
                "spec_id": spec_id,
                "class": spec.get("class"),
                "subject": spec.get("subject"),
                "academic_year": spec.get("academic_year"),
                "q_num": spec.get("q_num"),
                "chapter_slug": spec.get("chapter_slug"),
                "diagram_types": spec.get("diagram_types") or [],
                "svg_path": str(svg_file),
                "manim_stub_path": manim_rel,
                "diagram_mode": "redraw_spec_only",
                "allow_cropped_images": False,
                "status": "original_svg_rendered",
            }
        )

    manifest = {
        "schema_version": 1,
        "generated_at": utc_now(),
        "ai_tokens_used": 0,
        "policy": {
            "allow_cropped_images": False,
            "diagram_mode": "redraw_spec_only",
        },
        "total_rendered": len(rendered),
        "counts_by_primary_type": counts_by_type,
        "items": rendered,
    }
    manifest_file = Path(manifest_out_path)
    manifest_file.parent.mkdir(parents=True, exist_ok=True)
    manifest_file.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    logger.info("Rendered %d original SVGs -> %s (manifest: %s)", len(rendered), out_dir, manifest_file)
    return manifest


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render clean original SVG & Manim diagrams from redraw_specs.json.")
    parser.add_argument("--specs", default="data/papers/redraw_specs.json", help="Path to redraw_specs.json")
    parser.add_argument("--svg-dir", default="data/papers/redrawn_svgs", help="Output directory for original SVGs")
    parser.add_argument("--manifest", default="data/papers/redraw_manifest.json", help="Output manifest JSON path")
    parser.add_argument("--manim-dir", default=None, help="Optional output directory for Manim scene stubs")
    parser.add_argument("--limit", type=int, default=None, help="Optional max specs to render")
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    manifest = build_redraw_assets(
        specs_path=args.specs,
        svg_out_dir=args.svg_dir,
        manifest_out_path=args.manifest,
        manim_out_dir=args.manim_dir,
        limit=args.limit,
    )
    print(json.dumps({"total_rendered": manifest["total_rendered"], "counts": manifest["counts_by_primary_type"]}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
