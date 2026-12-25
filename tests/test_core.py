"""Unit tests for pure deterministic pipeline logic and SQLite persistence."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.comment_rules import classify_comment
from src.db import ResearchDB
from src.discover import _compile_patterns, matches_track
from src.transcripts import (
    deduplicate_rolling_segments,
    parse_chapters_from_description,
    slice_transcript_into_chapters,
)
from src.videos import parse_iso_duration, run_videos
from src.yt_dlp_fallback import (
    _is_playlist_id,
    _is_video_id,
    format_upload_date,
    normalize_yt_dlp_comments,
    normalize_yt_dlp_video,
)


class TestPipelineCore(unittest.TestCase):
    def test_parse_iso_duration(self) -> None:
        self.assertEqual(parse_iso_duration("PT2H15M30S"), 8130)
        self.assertEqual(parse_iso_duration("PT45M"), 2700)
        self.assertEqual(parse_iso_duration("PT1H"), 3600)
        self.assertEqual(parse_iso_duration("PT59S"), 59)
        self.assertEqual(parse_iso_duration("P1DT2H0M5S"), 93605)
        self.assertEqual(parse_iso_duration(""), 0)

    def test_comment_classification_english_and_hinglish(self) -> None:
        req = classify_comment("Sir please upload Exercise 2.4 Q5, samajh nahi aaya?", like_count=12)
        self.assertEqual(req["category"], "missing_or_request")
        self.assertIn("req:samajh_nahi", str(req["matched_signals"]))

        liked = classify_comment("Best explanation! Concept crystal clear ho gaya, thanks sir", like_count=50)
        self.assertEqual(liked["category"], "liked")
        self.assertIn("like:crystal_clear", str(liked["matched_signals"]))

        both = classify_comment("Amazing trick! Please make next part PDF notes too?", like_count=5)
        self.assertEqual(both["category"], "both")

        other = classify_comment("First comment", like_count=0)
        self.assertEqual(other["category"], "other")

    def test_matches_track(self) -> None:
        g = _compile_patterns([r"class\s*9\b", r"\b9th\b"])
        s = _compile_patterns([r"math", r"polynomial"])
        o = _compile_patterns([r"class\s*10\b"])
        self.assertTrue(matches_track("Class 9 Maths Polynomials One Shot", g, s, o))
        self.assertFalse(matches_track("Class 10 Maths Polynomials", g, s, o))
        self.assertFalse(matches_track("Class 9 Science Force", g, s, o))

    def test_parse_chapters_and_slice(self) -> None:
        desc = """
        Full Class 9 Maths Lecture
        00:00 Introduction
        12:30 Number System Basics
        1:05:10 Irrational Numbers
        """
        chapters = parse_chapters_from_description(desc, duration_sec=5400)
        self.assertEqual(len(chapters), 3)
        self.assertEqual(chapters[0], (0, "Introduction"))
        self.assertEqual(chapters[1], (750, "Number System Basics"))
        self.assertEqual(chapters[2], (3910, "Irrational Numbers"))

        segs = [
            {"start": 10.0, "duration": 4.0, "text": "welcome to chapter one"},
            {"start": 800.0, "duration": 4.0, "text": "natural numbers and integers"},
            {"start": 4000.0, "duration": 4.0, "text": "root two is irrational"},
        ]
        sliced = slice_transcript_into_chapters(segs, desc, duration_sec=5400, chunk_minutes=10)
        self.assertEqual(len(sliced), 3)
        self.assertEqual(sliced[0]["title"], "Introduction")
        self.assertEqual(sliced[2]["title"], "Irrational Numbers")
        self.assertGreater(sliced[0]["est_tokens"], 0)

    def test_slice_fallback_chunking(self) -> None:
        segs = [
            {"start": 30.0, "duration": 5.0, "text": "part one words here"},
            {"start": 700.0, "duration": 5.0, "text": "part two words here"},
        ]
        sliced = slice_transcript_into_chapters(segs, description="No timestamps", duration_sec=1200, chunk_minutes=10)
        self.assertEqual(len(sliced), 2)
        self.assertIn("Chunk 1", sliced[0]["title"])
        self.assertIn("Chunk 2", sliced[1]["title"])

    def test_deduplicate_rolling_segments(self) -> None:
        raw = [
            {"start": 0.0, "duration": 2.0, "text": "[Music] hello students welcome to class"},
            {"start": 2.0, "duration": 2.0, "text": "hello students welcome to class"},
            {"start": 4.0, "duration": 2.0, "text": "welcome to class nine maths"},
        ]
        deduped = deduplicate_rolling_segments(raw)
        joined = " ".join(s["text"] for s in deduped)
        self.assertEqual(joined, "hello students welcome to class nine maths")

    def test_yt_dlp_normalization_helpers(self) -> None:
        self.assertEqual(format_upload_date("20261225"), "2026-12-25")
        self.assertEqual(format_upload_date(""), "")
        self.assertTrue(_is_video_id("gi2jovZ7UGs"))
        self.assertFalse(_is_video_id("PLVLoWQFkZbhWcuTEpX04Be5CmPqGwrjxR"))
        self.assertTrue(_is_playlist_id("PLVLoWQFkZbhWcuTEpX04Be5CmPqGwrjxR"))
        self.assertFalse(_is_playlist_id("gi2jovZ7UGs"))

        v = normalize_yt_dlp_video(
            {
                "id": "gi2jovZ7UGs",
                "title": "Number Systems Class 9",
                "description": "00:00 Intro",
                "upload_date": "20250401",
                "duration": 4314,
                "view_count": 1000,
                "like_count": 50,
                "comment_count": 10,
                "tags": ["ncert"],
                "language": "en",
            },
            channel_id="UC123",
            track_id="class_9_maths",
        )
        self.assertEqual(v["published_at"], "2025-04-01")
        self.assertEqual(v["duration_sec"], 4314)
        self.assertEqual(v["channel_id"], "UC123")

        comms = normalize_yt_dlp_comments(
            [
                {"id": "c1", "parent": "root", "author": "A", "text": "Great!", "like_count": 5, "timestamp": 1700000000},
                {"id": "c2", "parent": "c1", "author": "B", "text": "Reply", "like_count": 1},
                {"id": "c3", "author": "C", "text": "Top no parent", "like_count": 2},
            ]
        )
        self.assertEqual([c["comment_id"] for c in comms], ["c1", "c3"])
        self.assertTrue(comms[0]["published_at"].startswith("2023-"))

    def test_db_journal_mode_upserts_and_resume_skip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            with ResearchDB(db_path) as db:
                mode = db.conn.execute("PRAGMA journal_mode;").fetchone()[0]
                self.assertEqual(str(mode).lower(), "delete")

                db.upsert_track("class_9_maths", {"queries": ["test"]})
                db.upsert_channel(
                    {
                        "channel_id": "UC123",
                        "handle": "@test",
                        "title": "Test Channel",
                        "subscriber_count": 10000,
                        "view_count": 100000,
                        "video_count": 50,
                        "uploads_playlist_id": "UU123",
                    }
                )
                db.replace_track_channels(
                    "class_9_maths",
                    [
                        {
                            "channel_id": "UC123",
                            "role": "top",
                            "rank": 1,
                            "relevance_score": 99.5,
                            "matched_queries": ["test"],
                        }
                    ],
                )
                db.upsert_video(
                    {
                        "video_id": "vid1",
                        "channel_id": "UC123",
                        "track_id": "class_9_maths",
                        "title": "Class 9 Maths Test",
                        "duration_sec": 3600,
                        "view_count": 5000,
                    }
                )
                db.upsert_transcript(
                    "vid1",
                    language="en",
                    is_generated=True,
                    source="innertube_android",
                    status="ok",
                    full_text="one two three four five",
                    chapters=[
                        {
                            "chapter_index": 0,
                            "title": "Intro",
                            "start_sec": 0,
                            "end_sec": 600,
                            "word_count": 5,
                            "est_tokens": 7,
                            "text": "one two three four five",
                        }
                    ],
                )
                self.assertEqual(len(db.get_track_videos("class_9_maths")), 1)
                self.assertIn("vid1", db.get_video_ids_with_transcripts("class_9_maths"))

                # Resume skip: channel already has 1 video >= videos_per_channel=1.
                res = run_videos(
                    client=None,
                    db=db,
                    track_id="class_9_maths",
                    config={"videos_per_channel": 1},
                    refresh=False,
                )
                self.assertEqual(res["skipped_channels"], 1)
                self.assertEqual(res["videos_saved"], 0)


if __name__ == "__main__":
    unittest.main()
