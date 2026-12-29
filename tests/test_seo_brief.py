"""Unit tests for src/seo_brief.py (SEO brief & Frame Sutra playlist gap exporter)."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.seo_brief import (
    _safe_tag_total_len,
    build_seo_brief,
    is_clean_seo_query,
    playlist_matches_track,
)


class TestSeoBrief(unittest.TestCase):
    def test_is_clean_seo_query_strips_competitors_and_unsafe(self) -> None:
        self.assertTrue(is_clean_seo_query("class 9 maths number system important questions"))
        self.assertFalse(is_clean_seo_query("class 9 maths number system one shot ritik sir"))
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

    def test_build_seo_brief_classifies_covered_partial_and_missing(self) -> None:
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
        ncert_chapter_no: 1
        match_patterns: ["orienting\\\\s*yourself", "coordinate"]
      - slug: number_systems
        title: Number Systems
        ncert_chapter_no: 3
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

            (track_dir / "dataset_index.json").write_text(
                json.dumps(
                    {
                        "track_id": "class_9_maths",
                        "chapter_coverage": {
                            "chapters": [
                                {"slug": "triangles", "video_count": 8, "avg_views_per_day": 120.5},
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
                        "channel_handle": "@motionpadhai",
                        "channel_title": "Frame Sutra",
                        "synced_at": "2026-12-29T00:00:00Z",
                        "playlists": [
                            {
                                "playlist_id": "PL1",
                                "title": "Class 9 Maths Chapter 1: Orienting Yourself (Coordinate Geometry)",
                                "url": "https://www.youtube.com/playlist?list=PL1",
                                "is_shorts_playlist": False,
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
                                "video_count": 1,
                                "videos": [
                                    {"video_id": "v4", "title": "Natural Numbers Intro", "duration_sec": 350},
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
            self.assertEqual(brief["summary"]["covered_chapters"], 1)
            self.assertEqual(brief["summary"]["partial_chapters"], 1)
            self.assertEqual(brief["summary"]["missing_chapters"], 1)

            coord = brief["chapters"]["coordinate_geometry"]
            self.assertEqual(coord["status"], "covered")
            # Competitor query ("pw") must be filtered out.
            self.assertTrue(all("pw" not in q.lower() for q in coord["autocomplete_queries"]))
            self.assertLessEqual(_safe_tag_total_len(coord["seo_packaging_hints"]["tag_seeds"]), 450)

            num_sys = brief["chapters"]["number_systems"]
            self.assertEqual(num_sys["status"], "partial")
            self.assertEqual(num_sys["fs_coverage"]["video_count"], 1)

            tri = brief["chapters"]["triangles"]
            self.assertEqual(tri["status"], "missing")
            rec_kinds = [r["kind"] for r in tri["recommended_additions"]]
            self.assertIn("playlist", rec_kinds)
            self.assertIn("important_questions", rec_kinds)
            self.assertIn("hard_questions", rec_kinds)
            self.assertIn("shorts_funnel", rec_kinds)

    def test_sync_channel_playlists_rejects_invalid_handle_and_parses_mocked_yt_dlp(self) -> None:
        from unittest.mock import patch
        from src.seo_brief import sync_channel_playlists

        with self.assertRaises(ValueError):
            sync_channel_playlists(channel_handle="@bad;rm -rf /")

        root_payload = json.dumps(
            {
                "channel": "Frame Sutra",
                "channel_id": "UC_TEST",
                "entries": [
                    {"id": "PL_OK_1", "title": "Class 9 Maths Ch 1 Shorts | Ganita Manjari"},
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

        with tempfile.TemporaryDirectory() as tmp:
            out_path = Path(tmp) / "channel_playlists.json"
            with patch("src.seo_brief.subprocess.run", side_effect=[FakeProc(root_payload), FakeProc(pl_payload)]):
                snap = sync_channel_playlists(channel_handle="motionpadhai", output_path=out_path)

            self.assertTrue(out_path.exists())
            self.assertEqual(snap["channel_handle"], "@motionpadhai")
            self.assertEqual(snap["playlist_count"], 1)
            self.assertEqual(snap["total_videos"], 1)
            self.assertTrue(snap["playlists"][0]["is_shorts_playlist"])
            self.assertEqual(snap["playlists"][0]["videos"][0]["video_id"], "vid1")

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


if __name__ == "__main__":
    unittest.main()
