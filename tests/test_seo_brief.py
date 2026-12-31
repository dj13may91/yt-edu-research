"""Unit tests for src/seo_brief.py (SEO brief & Frame Sutra playlist gap exporter)."""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.seo_brief import (
    _safe_tag_total_len,
    _sanitize_seo_text,
    build_seo_brief,
    is_clean_seo_query,
    playlist_matches_track,
    sync_channel_playlists,
)


class TestSeoBrief(unittest.TestCase):
    def test_is_clean_seo_query_strips_competitors_sir_maam_and_preserves_apostrophes(self) -> None:
        self.assertTrue(is_clean_seo_query("class 9 maths heron's formula important questions"))
        self.assertEqual(_sanitize_seo_text("Heron's Formula <test>"), "Heron's Formula test")
        self.assertFalse(is_clean_seo_query("class 9 maths number system one shot ritik sir"))
        self.assertFalse(is_clean_seo_query("class 10 maths circles one shot prashant sir"))
        self.assertFalse(is_clean_seo_query("class 9 maths triangles byju's"))
        self.assertFalse(is_clean_seo_query("class 9 maths polynomials physics wallah"))
        self.assertFalse(is_clean_seo_query("class 9 maths triangles magnet brains"))
        self.assertFalse(is_clean_seo_query("a"))

    def test_playlist_matches_track_strict_class_and_subject(self) -> None:
        self.assertTrue(
            playlist_matches_track(
                "Class 9 Maths Chapter 3: The World of Numbers | Ganita Manjari",
                "class_9_maths",
            )
        )
        self.assertTrue(
            playlist_matches_track(
                "Class 9 Ganita Manjari Ch 1 Coordinates",
                "class_9_maths",
            )
        )
        self.assertFalse(
            playlist_matches_track(
                "Class 9 Maths Chapter 3: The World of Numbers | Ganita Manjari",
                "class_10_maths",
            )
        )
        self.assertFalse(
            playlist_matches_track(
                "Class 9 Maths Chapter 3: The World of Numbers | Ganita Manjari",
                "class_9_science",
            )
        )

    def test_build_seo_brief_real_coverage_schema_and_attribution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            track_dir = exports / "class_9_maths"
            track_dir.mkdir(parents=True)

            chapters_yaml = root / "chapters.yaml"
            chapters_yaml.write_text(
                """
tracks:
  class_9_maths:
    chapters:
      - slug: coordinate_geometry
        title: Coordinate Geometry
        ncert_chapter_no: 3
        match_patterns: ["orienting\\\\s*yourself", "coordinate"]
      - slug: number_systems
        title: Number Systems
        ncert_chapter_no: 1
        match_patterns: ["number\\\\s*system", "world\\\\s*of\\\\s*numbers"]
      - slug: triangles
        title: Triangles
        ncert_chapter_no: 7
        match_patterns: ["\\\\btriangles?\\\\b"]
""".strip()
                + "\n",
                encoding="utf-8",
            )

            (track_dir / "autocomplete.json").write_text(
                json.dumps(
                    {
                        "track_id": "class_9_maths",
                        "chapters": {
                            "coordinate_geometry": [
                                "class 9 maths coordinate geometry one shot",
                                "class 9 maths coordinate geometry pw",
                                "class 9 maths coordinate geometry Acme Academy",
                            ],
                            "number_systems": [
                                "class 9 maths number system important questions",
                                "class 9 maths number system one shot",
                            ],
                            "triangles": [
                                "class 9 maths triangles important questions",
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )

            (track_dir / "question_research.json").write_text(
                json.dumps(
                    {
                        "track_id": "class_9_maths",
                        "chapter_matrix": [
                            {
                                "chapter_slug": "triangles",
                                "books": {"ncert": 12},
                                "question_types": {"proof_theorem": 6, "important_repeated": 4},
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )

            # Uses exact query_db.get_chapter_coverage schema (chapter_slug, videos, captions_ok, top_subtags).
            (track_dir / "dataset_index.json").write_text(
                json.dumps(
                    {
                        "track_id": "class_9_maths",
                        "top_channels": [{"title": "Acme Academy", "handle": "@acmeacademy"}],
                        "chapter_coverage": {
                            "chapters": [
                                {
                                    "chapter_slug": "triangles",
                                    "videos": 20,
                                    "captions_ok": 15,
                                    "avg_views_per_day": 120.5,
                                    "request_comments": 42,
                                    "top_subtags": {"concept_confusion": 18, "missing_example_or_pyq": 11},
                                }
                            ]
                        },
                    }
                ),
                encoding="utf-8",
            )

            playlists_path = root / "channel_playlists.json"
            playlists_path.write_text(
                json.dumps(
                    {
                        "visibility_scope": "public_only",
                        "channel_handle": "@motionpadhai",
                        "channel_title": "Frame Sutra",
                        "synced_at": "2026-12-29T00:00:00Z",
                        "playlists": [
                            {
                                "playlist_id": "PL1",
                                "title": "Class 9 Maths Chapter 1: Orienting Yourself (Coordinate Geometry)",
                                "url": "https://www.youtube.com/playlist?list=PL1",
                                "is_shorts_playlist": False,
                                "fetch_status": "ok",
                                "video_count": 3,
                                "videos": [
                                    {"video_id": "v1", "title": "Coordinates Intro", "duration_sec": 400},
                                    {"video_id": "v2", "title": "Coordinates One Shot", "duration_sec": 900},
                                    {"video_id": "v3", "title": "Ex 1.1 Q1", "duration_sec": 300},
                                ],
                            },
                            {
                                "playlist_id": "PL2",
                                "title": "Class 9 Maths Chapter 3: The World of Numbers | Ganita Manjari",
                                "url": "https://www.youtube.com/playlist?list=PL2",
                                "is_shorts_playlist": False,
                                "fetch_status": "ok",
                                "video_count": 1,
                                "videos": [
                                    {"video_id": "v4", "title": "Natural Numbers Intro", "duration_sec": 350},
                                ],
                            },
                            {
                                # Multi-chapter playlist: only videos whose own title matches should be attributed.
                                "playlist_id": "PL_MULTI",
                                "title": "Class 9 Maths Number System & Triangles Marathon",
                                "url": "https://www.youtube.com/playlist?list=PL_MULTI",
                                "is_shorts_playlist": False,
                                "fetch_status": "ok",
                                "video_count": 1,
                                "videos": [
                                    {"video_id": "v_unassigned", "title": "General Exam Tips", "duration_sec": 500},
                                ],
                            },
                        ],
                    }
                ),
                encoding="utf-8",
            )

            brief = build_seo_brief(
                "class_9_maths",
                exports_root=exports,
                chapters_path=chapters_yaml,
                patterns_path=root / "missing_patterns.json",
                playlists_path=playlists_path,
                write_file=True,
            )

            self.assertTrue((track_dir / "seo_brief.json").exists())
            self.assertEqual(brief["channel_snapshot"]["visibility_scope"], "public_only")
            self.assertEqual(brief["summary"]["covered_chapters"], 1)
            self.assertEqual(brief["summary"]["partial_chapters"], 1)
            self.assertEqual(brief["summary"]["missing_chapters"], 1)

            coord = brief["chapters"]["coordinate_geometry"]
            self.assertEqual(coord["status"], "covered")
            # Competitor queries ("pw" and discovered "Acme Academy") must be filtered out.
            self.assertTrue(all("pw" not in q.lower() and "acme" not in q.lower() for q in coord["autocomplete_queries"]))
            # class_9_maths omits ambiguous numeric chapter tag ("class 9 maths ch 3").
            self.assertTrue(all("ch 3" not in t.lower() for t in coord["seo_packaging_hints"]["tag_seeds"]))
            self.assertLessEqual(_safe_tag_total_len(coord["seo_packaging_hints"]["tag_seeds"]), 450)

            num_sys = brief["chapters"]["number_systems"]
            self.assertEqual(num_sys["status"], "partial")
            self.assertEqual(num_sys["fs_coverage"]["video_count"], 1)

            # Triangles must remain missing (multi-chapter playlist with generic video must NOT overcount it)
            # AND real competitor_metrics from chapter_coverage must be populated!
            tri = brief["chapters"]["triangles"]
            self.assertEqual(tri["status"], "missing")
            self.assertEqual(tri["competitor_metrics"]["video_count"], 20)
            self.assertEqual(tri["competitor_metrics"]["caption_coverage_pct"], 75.0)
            self.assertEqual(tri["competitor_metrics"]["request_comments"], 42)
            self.assertEqual(tri["student_request_subtags"], ["concept_confusion", "missing_example_or_pyq"])
            rec_kinds = [r["kind"] for r in tri["recommended_additions"]]
            self.assertIn("playlist", rec_kinds)
            self.assertIn("one_shot", rec_kinds)
            self.assertIn("important_questions", rec_kinds)
            self.assertIn("hard_questions", rec_kinds)
            self.assertIn("shorts_funnel", rec_kinds)

    def test_sync_channel_playlists_handles_timeout_and_invalid_handle(self) -> None:
        with self.assertRaises(ValueError):
            sync_channel_playlists(channel_handle="@bad;rm -rf /")

        root_payload = json.dumps(
            {
                "channel": "Frame Sutra",
                "channel_id": "UC_TEST",
                "entries": [
                    {"id": "PL_OK_1", "title": "Class 9 Maths Ch 1 Shorts | Ganita Manjari"},
                    {"id": "PL_SLOW", "title": "Class 9 Maths Chapter 3: The World of Numbers"},
                    {"id": "../bad_id", "title": "Should be skipped"},
                ],
            }
        )
        pl_payload = json.dumps(
            {
                "entries": [
                    {"id": "vid1", "title": "Coordinates Trick #shorts", "duration": 45},
                    {"id": "vid2", "title": "[Private video]", "duration": 60},
                ]
            }
        )

        class FakeProc:
            def __init__(self, stdout: str) -> None:
                self.returncode = 0
                self.stdout = stdout
                self.stderr = ""

        def fake_run(cmd, **kwargs):
            url = cmd[-1]
            if url.endswith("/playlists"):
                return FakeProc(root_payload)
            if "PL_SLOW" in url:
                raise subprocess.TimeoutExpired(cmd=cmd, timeout=5)
            return FakeProc(pl_payload)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_path = root / "channel_playlists.json"
            with patch("src.seo_brief.subprocess.run", side_effect=fake_run):
                snap = sync_channel_playlists(channel_handle="motionpadhai", output_path=out_path, max_workers=2)

            self.assertEqual(snap["visibility_scope"], "public_only")
            self.assertEqual(snap["playlist_count"], 2)
            self.assertEqual(snap["failed_playlist_fetches"], 1)
            self.assertEqual(snap["total_videos"], 1)

            by_id = {p["playlist_id"]: p for p in snap["playlists"]}
            self.assertEqual(by_id["PL_OK_1"]["fetch_status"], "ok")
            self.assertEqual(by_id["PL_OK_1"]["video_count"], 1)
            self.assertEqual(by_id["PL_SLOW"]["fetch_status"], "timeout")
            self.assertIsNone(by_id["PL_SLOW"]["video_count"])

            # Downstream build_seo_brief must classify timed-out playlist chapter as "unknown", not "missing".
            chapters_yaml = root / "chapters.yaml"
            chapters_yaml.write_text(
                """
tracks:
  class_9_maths:
    chapters:
      - slug: number_systems
        title: Number Systems
        ncert_chapter_no: 1
        match_patterns: ["world\\\\s*of\\\\s*numbers"]
""".strip()
                + "\n",
                encoding="utf-8",
            )
            brief = build_seo_brief(
                "class_9_maths",
                exports_root=root / "exports",
                chapters_path=chapters_yaml,
                patterns_path=root / "missing.json",
                playlists_path=out_path,
                write_file=False,
            )
            ns = brief["chapters"]["number_systems"]
            self.assertEqual(ns["status"], "unknown")
            self.assertTrue(ns["fs_coverage"]["fetch_incomplete"])
            self.assertIsNone(ns["fs_coverage"]["video_count"])
            self.assertEqual([r["kind"] for r in ns["recommended_additions"]], ["resync_playlist"])

    def test_build_seo_brief_integrates_exam_weightage_and_synthesizes_missing_taxonomy(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            track_dir = exports / "class_10_maths"
            track_dir.mkdir(parents=True)

            patterns_path = root / "patterns.json"
            patterns_path.write_text(
                json.dumps(
                    {
                        "groups": [
                            {
                                "track_id": "class_10_maths",
                                "exam_type": "sqp",
                                "chapter_heatmap": [
                                    {"slug": "circles", "title": "Circles", "question_count": 58, "marks": 63, "marks_share_pct": 14.5, "redraw_count": 8},
                                    {"slug": "unmapped", "title": "Unmapped", "question_count": 10, "marks": 10, "marks_share_pct": 2.0, "redraw_count": 0},
                                ],
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )

            brief = build_seo_brief(
                "class_10_maths",
                exports_root=exports,
                chapters_path=root / "nonexistent_chapters.yaml",
                patterns_path=patterns_path,
                playlists_path=root / "nonexistent_playlists.json",
                write_file=False,
            )

            self.assertIn("circles", brief["chapters"])
            self.assertNotIn("unmapped", brief["chapters"])
            circles = brief["chapters"]["circles"]
            self.assertEqual(circles["exam_weightage"]["marks_share_pct"], 14.5)
            self.assertGreaterEqual(circles["priority_score"], 55)

    def test_class_9_maths_ganita_manjari_taxonomy_and_handle(self) -> None:
        import yaml
        from src.seo_brief import _compile_chapter_patterns, match_chapter_slugs, parse_args

        self.assertEqual(parse_args([]).channel_handle, "@framesutrastudy")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            track_dir = exports / "class_9_maths"
            track_dir.mkdir(parents=True)
            (track_dir / "autocomplete.json").write_text(
                json.dumps(
                    {
                        "chapters": {
                            "coordinate_geometry": [
                                "class 9 maths ch 3 coordinate geometry one shot",
                                "class 9 maths coordinate geometry one shot",
                            ]
                        }
                    }
                ),
                encoding="utf-8",
            )
            brief = build_seo_brief(
                "class_9_maths",
                exports_root=exports,
                chapters_path=Path("config/chapters.yaml"),
                patterns_path=root / "missing_patterns.json",
                playlists_path=root / "missing_playlists.json",
                write_file=False,
            )
            expected_by_no = {
                "1": "coordinate_geometry",
                "2": "polynomials",
                "3": "number_systems",
                "4": "algebraic_identities",
                "5": "circles",
                "6": "perimeter_and_area",
                "7": "probability",
                "8": "sequences_and_progressions",
                "9": "propositions_and_converses",
                "10": "statistics",
                "11": "world_of_algorithms",
                "12": "quadrilaterals",
                "13": "linear_equations_two_variables",
                "14": "surface_areas_volumes",
            }
            self.assertEqual(brief["chapters_by_no"], expected_by_no)
            self.assertEqual(brief["summary"]["total_chapters"], 14)

            # Legacy-only chapters stay in chapters for historical lookup but are excluded from gaps.
            gap_slugs = {g["slug"] for g in brief["summary"]["top_priority_gaps"]}
            for legacy_slug, legacy_no in [
                ("euclids_geometry", 5),
                ("lines_and_angles", 6),
                ("triangles", 7),
                ("herons_formula", 10),
            ]:
                ch = brief["chapters"][legacy_slug]
                self.assertIsNone(ch["ncert_chapter_no"])
                self.assertEqual(ch["legacy_ncert_chapter_no"], legacy_no)
                self.assertTrue(ch["legacy_only"])
                self.assertEqual(ch["recommended_additions"], [])
                self.assertNotIn(legacy_slug, gap_slugs)

            # Unresearched new chapters are explicitly flagged.
            self.assertEqual(brief["chapters"]["world_of_algorithms"]["research_status"], "not_researched")
            self.assertEqual(brief["chapters"]["coordinate_geometry"]["research_status"], "researched")

            # Mismatched legacy chapter-numbered queries are separated from active queries & tag_seeds.
            coord = brief["chapters"]["coordinate_geometry"]
            self.assertEqual(coord["legacy_queries"], ["class 9 maths ch 3 coordinate geometry one shot"])
            self.assertNotIn("class 9 maths ch 3 coordinate geometry one shot", coord["autocomplete_queries"])
            self.assertNotIn("class 9 maths ch 3 coordinate geometry one shot", coord["seo_packaging_hints"]["tag_seeds"])
            self.assertIn("class 9 maths coordinate geometry one shot", coord["autocomplete_queries"])
            self.assertEqual(brief["channel_snapshot"]["channel_handle"], "@framesutrastudy")

        # Positive & negative pattern matching checks for tightened patterns.
        raw_cfg = yaml.safe_load(Path("config/chapters.yaml").read_text(encoding="utf-8"))
        compiled = _compile_chapter_patterns(raw_cfg["tracks"]["class_9_maths"]["chapters"])
        self.assertNotIn("world_of_algorithms", match_chapter_slugs("Euclid's Division Algorithm Class 10", compiled))
        self.assertIn("world_of_algorithms", match_chapter_slugs("The World of Algorithms | Class 9 Ganita Manjari", compiled))
        self.assertNotIn("propositions_and_converses", match_chapter_slugs("Converse of Mid Point Theorem Class 9", compiled))
        self.assertIn("propositions_and_converses", match_chapter_slugs("Propositions and their Converses One-Shot", compiled))
        self.assertNotIn("perimeter_and_area", match_chapter_slugs("Area of Triangle using Heron's Formula", compiled))
        self.assertIn("perimeter_and_area", match_chapter_slugs("Measuring Space: Perimeter and Area Class 9", compiled))
        self.assertNotIn("circles", match_chapter_slugs("Moving Up and Down the Number Line", compiled))
        self.assertIn("circles", match_chapter_slugs("I'm Up and Down, and Round and Round Class 9", compiled))

    def test_class_7_and_8_maths_taxonomies_and_patterns(self) -> None:
        import yaml
        from src.seo_brief import _compile_chapter_patterns, match_chapter_slugs

        raw_cfg = yaml.safe_load(Path("config/chapters.yaml").read_text(encoding="utf-8"))
        c7 = raw_cfg["tracks"]["class_7_maths"]["chapters"]
        c8 = raw_cfg["tracks"]["class_8_maths"]["chapters"]
        self.assertEqual(len(c7), 13)
        self.assertEqual(len(c8), 13)
        self.assertEqual([c["ncert_chapter_no"] for c in c7], list(range(1, 14)))
        self.assertEqual([c["ncert_chapter_no"] for c in c8], list(range(1, 14)))

        comp7 = _compile_chapter_patterns(c7)
        self.assertIn("integers", match_chapter_slugs("Working with Integers | Class 7 Ganita Prakash", comp7))
        self.assertIn("fractions_and_decimals", match_chapter_slugs("A Peek Beyond the Point Class 7 Maths", comp7))
        self.assertIn("simple_equations", match_chapter_slugs("Finding the Unknown Class 7 Ganita Prakash", comp7))
        self.assertIn("triangle_and_its_properties", match_chapter_slugs("A Tale of Three Intersecting Lines Class 7", comp7))

        comp8 = _compile_chapter_patterns(c8)
        self.assertIn("rational_numbers", match_chapter_slugs("Fraction In Disguise Class 8 Maths || Ganit Prakash", comp8))
        self.assertIn("exponents_and_powers", match_chapter_slugs("Power Play Class 8 Maths Ganita Prakash", comp8))
        self.assertIn("comparing_quantities", match_chapter_slugs("Proportional Reasoning & Compound Interest Class 8", comp8))
        self.assertIn("factorisation", match_chapter_slugs("Splitting the Middle Term | Class 8 Maths", comp8))


if __name__ == "__main__":
    unittest.main()
