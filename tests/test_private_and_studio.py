"""Unit tests for private/unlisted channel reconciliation and YouTube Studio feedback importer."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.seo_brief import build_seo_brief
from src.studio_feedback import (
    analyze_studio_feedback,
    parse_studio_content_csv,
    parse_studio_search_terms_csv,
)


CHAPTERS_FIXTURE = """
tracks:
  class_9_maths:
    chapters:
      - slug: coordinate_geometry
        title: "Orienting Yourself: The Use of Coordinates"
        ncert_chapter_no: 1
        match_patterns: ["coordinate\\\\s*geometry", "orienting\\\\s*yourself"]
      - slug: polynomials
        title: Introduction to Linear Polynomials
        ncert_chapter_no: 2
        match_patterns: ["polynomial"]
""".strip() + "\n"


class TestPrivateCoverageAndStudioFeedback(unittest.TestCase):
    def test_private_coverage_reconciles_without_leaking_unlisted_ids_or_titles(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            (exports / "class_9_maths").mkdir(parents=True)
            chapters_yaml = root / "chapters.yaml"
            chapters_yaml.write_text(CHAPTERS_FIXTURE, encoding="utf-8")

            # Empty public playlists snapshot.
            playlists_path = root / "channel_playlists.json"
            playlists_path.write_text(
                json.dumps(
                    {
                        "channel_handle": "@framesutrastudy",
                        "visibility_scope": "public_only",
                        "playlists": [],
                    }
                ),
                encoding="utf-8",
            )

            # Local-only private/unlisted catalog with secret IDs and titles.
            private_path = root / "channel_catalog.local.json"
            private_path.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "synced_at": "2026-12-31T12:00:00Z",
                        "playlists": [
                            {
                                "playlist_id": "PL_SECRET_UNLISTED_01",
                                "title": "Class 9 Maths Coordinate Geometry Draft",
                                "privacy_status": "unlisted",
                                "item_count": 3,
                            },
                            {
                                "playlist_id": "PL_CLASS10_OTHER",
                                "title": "Class 10 Maths Polynomials Draft",
                                "privacy_status": "unlisted",
                                "item_count": 4,
                            },
                        ],
                        "videos": [
                            {
                                "video_id": "SECRET_VID_001",
                                "title": "Class 9 Maths Coordinate Geometry One Shot Secret Draft",
                                "privacy_status": "unlisted",
                            },
                            {
                                "video_id": "SECRET_VID_002",
                                "title": "Class 9 Maths Coordinate Geometry Important Questions Draft",
                                "privacy_status": "unlisted",
                            },
                            {
                                "video_id": "SECRET_VID_003",
                                "title": "Class 9 Maths Coordinate Geometry Trick #shorts",
                                "privacy_status": "private",
                            },
                            {
                                "video_id": "SECRET_CLASS10_VID",
                                "title": "Class 10 Maths Polynomials One Shot",
                                "privacy_status": "unlisted",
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
                patterns_path=root / "missing.json",
                playlists_path=playlists_path,
                private_catalog_path=private_path,
                write_file=True,
            )

            serialized = json.dumps(brief)
            # Privacy invariant: zero unlisted/private video IDs, playlist IDs, or titles may appear.
            for secret in (
                "SECRET_VID_001",
                "SECRET_VID_002",
                "SECRET_VID_003",
                "PL_SECRET_UNLISTED_01",
                "Secret Draft",
                "SECRET_CLASS10_VID",
            ):
                self.assertNotIn(secret, serialized)

            self.assertEqual(brief["channel_snapshot"]["visibility_scope"], "public_plus_private_counts")
            self.assertEqual(brief["channel_snapshot"]["matched_non_public_videos"], 3)

            coord = brief["chapters"]["coordinate_geometry"]
            self.assertEqual(coord["status"], "covered")
            self.assertEqual(coord["fs_coverage"]["video_count"], 3)
            self.assertEqual(coord["fs_coverage"]["public_video_count"], 0)
            self.assertEqual(coord["fs_coverage"]["unlisted_video_count"], 2)
            self.assertEqual(coord["fs_coverage"]["private_video_count"], 1)
            self.assertTrue(coord["fs_coverage"]["formats_present"]["main_playlist"])
            self.assertTrue(coord["fs_coverage"]["formats_present"]["one_shot"])
            self.assertTrue(coord["fs_coverage"]["formats_present"]["shorts"])

            # Class 10 unlisted videos must NOT bleed into Class 9 polynomials.
            poly = brief["chapters"]["polynomials"]
            self.assertEqual(poly["status"], "missing")
            self.assertEqual(poly["fs_coverage"]["unlisted_video_count"], 0)

    def test_studio_csv_import_flags_and_seo_brief_integration(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exports = root / "exports"
            (exports / "class_9_maths").mkdir(parents=True)
            chapters_yaml = root / "chapters.yaml"
            chapters_yaml.write_text(CHAPTERS_FIXTURE, encoding="utf-8")

            content_csv = root / "Table data.csv"
            content_csv.write_text(
                "\ufeffContent,Video title,Views,Watch time (hours),Impressions,Impressions click-through rate (%),Average view duration,Average percentage viewed (%)\n"
                "Total,,1500,45.2,10000,4.1,04:12,35.0\n"
                "vid_low_ctr,Class 9 Maths Coordinate Geometry Full Explanation,220,8.5,1200,2.4%,03:10,24.5%\n"
                "vid_strong,Class 9 Maths Polynomials Visual Proof,850,31.0,4000,7.8%,06:40,58.2%\n",
                encoding="utf-8",
            )
            search_csv = root / "Search terms.csv"
            search_csv.write_text(
                "Search term,Views,Impressions,Impressions click-through rate (%)\n"
                "Total,200,1000,5.0%\n"
                "class 9 maths coordinate geometry quadrant trick,45,320,6.2%\n"
                "class 9 maths polynomials remainder theorem,30,210,5.5%\n",
                encoding="utf-8",
            )

            content_rows = parse_studio_content_csv(content_csv)
            search_rows = parse_studio_search_terms_csv(search_csv)
            self.assertEqual(len(content_rows), 2)
            self.assertEqual(content_rows[0]["avg_view_duration_sec"], 190)
            self.assertEqual(len(search_rows), 2)

            report = analyze_studio_feedback(
                "class_9_maths",
                content_rows=content_rows,
                search_term_rows=search_rows,
                chapters_path=chapters_yaml,
                exports_root=exports,
                write_file=True,
            )

            self.assertEqual(report["summary"]["total_videos_analyzed"], 2)
            self.assertEqual(report["summary"]["flagged_for_refresh"], 1)
            self.assertTrue(report["chapters"]["coordinate_geometry"]["needs_refresh"])
            self.assertFalse(report["chapters"]["polynomials"]["needs_refresh"])
            self.assertIn("high_impressions_low_ctr", report["chapters"]["coordinate_geometry"]["flags"])
            self.assertIn("low_avd", report["chapters"]["coordinate_geometry"]["flags"])
            self.assertEqual(
                report["chapters"]["coordinate_geometry"]["search_term_gaps"][0]["term"],
                "class 9 maths coordinate geometry quadrant trick",
            )

            # Verify build_seo_brief automatically integrates studio_feedback.json into recommendations.
            brief = build_seo_brief(
                "class_9_maths",
                exports_root=exports,
                chapters_path=chapters_yaml,
                patterns_path=root / "missing.json",
                playlists_path=root / "missing_pl.json",
                private_catalog_path=root / "missing_private.json",
                write_file=False,
            )
            rec_kinds = [r["kind"] for r in brief["chapters"]["coordinate_geometry"]["recommended_additions"]]
            self.assertIn("refresh_title_thumbnail", rec_kinds)
            self.assertIn("improve_hook_retention", rec_kinds)
            self.assertIsNotNone(brief["summary"]["studio_feedback_summary"])


if __name__ == "__main__":
    unittest.main()
