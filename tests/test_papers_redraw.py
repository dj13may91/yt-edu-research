"""Unit tests for the strict redraw_spec_only SVG & Manim diagram redraw pipeline."""

from __future__ import annotations

import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from src.papers_redraw import (
    build_redraw_assets,
    render_manim_stub_from_spec,
    render_svg_from_spec,
)


def _sample_spec(spec_id: str, diagram_type: str, chapter_slug: str = "triangles") -> dict:
    return {
        "spec_id": spec_id,
        "class": 10,
        "subject": "mathematics",
        "academic_year": "2024-25",
        "q_num": 12,
        "marks": 3,
        "chapter_slug": chapter_slug,
        "diagram_types": [diagram_type],
        "redraw_guidance": ["Clean original vector linework"],
        "diagram_mode": "redraw_spec_only",
        "allow_cropped_images": False,
        "status": "pending_original_svg",
    }


class TestPapersRedraw(unittest.TestCase):
    def test_enforces_redraw_spec_only_and_rejects_unsafe_spec_id(self) -> None:
        bad_crop = _sample_spec("valid_id_1", "geometry_figure")
        bad_crop["allow_cropped_images"] = True
        with self.assertRaises(ValueError):
            render_svg_from_spec(bad_crop)

        bad_mode = _sample_spec("valid_id_2", "geometry_figure")
        bad_mode["diagram_mode"] = "crop_from_pdf"
        with self.assertRaises(ValueError):
            render_svg_from_spec(bad_mode)

        traversal = _sample_spec("../../etc/passwd", "geometry_figure")
        with self.assertRaises(ValueError):
            render_svg_from_spec(traversal)

    def test_renders_valid_svg_and_manim_for_all_five_archetypes(self) -> None:
        cases = [
            ("spec_circle", "geometry_figure", "circles"),
            ("spec_triangle", "geometry_figure", "triangles"),
            ("spec_coord", "geometry_figure", "coordinate_geometry"),
            ("spec_ray", "ray_diagram", "light_reflection_refraction"),
            ("spec_circuit", "circuit", "electricity"),
            ("spec_graph", "graph", "linear_equations_two_variables"),
            ("spec_table", "table", "statistics"),
        ]
        for sid, dtype, chapter in cases:
            spec = _sample_spec(sid, dtype, chapter)
            spec["subject"] = 'Advanced "Core" Mathematics'
            svg = render_svg_from_spec(spec)
            root = ET.fromstring(svg)
            self.assertTrue(root.tag.endswith("svg"))
            self.assertIn("Original vector redraw", svg)

            manim_src = render_manim_stub_from_spec(spec)
            compile(manim_src, f"{sid}.py", "exec")

    def test_build_redraw_assets_writes_svgs_manim_and_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            specs_path = root / "redraw_specs.json"
            specs_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "specs": [
                            _sample_spec("paper_q1", "geometry_figure", "circles"),
                            _sample_spec("paper_q2", "ray_diagram", "light_reflection_refraction"),
                            _sample_spec("paper_q3", "circuit", "electricity"),
                        ],
                    }
                ),
                encoding="utf-8",
            )
            svg_dir = root / "svgs"
            manim_dir = root / "manim"
            manifest_path = root / "redraw_manifest.json"

            manifest = build_redraw_assets(
                specs_path=specs_path,
                svg_out_dir=svg_dir,
                manifest_out_path=manifest_path,
                manim_out_dir=manim_dir,
            )

            self.assertEqual(manifest["total_rendered"], 3)
            self.assertEqual(manifest["ai_tokens_used"], 0)
            self.assertFalse(manifest["policy"]["allow_cropped_images"])
            self.assertTrue((svg_dir / "paper_q1.svg").exists())
            self.assertTrue((manim_dir / "paper_q1.py").exists())
            self.assertTrue(manifest_path.exists())


if __name__ == "__main__":
    unittest.main()
