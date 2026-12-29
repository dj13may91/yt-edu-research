"""Unit tests for pure deterministic pipeline logic and SQLite persistence."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from query_db import _connect as query_connect, get_subtag_breakdown, get_top_requests
from src.comment_rules import classify_comment, derive_request_subtags
from src.db import ResearchDB
from src.discover import _compile_patterns, matches_track
from src.reclassify import reclassify_comments
from src.transcripts import (
    deduplicate_rolling_segments,
    parse_chapters_from_description,
    run_transcripts,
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

    def test_pacing_split_and_syllabus_mismatch(self) -> None:
        fast = classify_comment("Sir you are speaking too fast, please slow down")
        self.assertEqual(fast["category"], "missing_or_request")
        self.assertIn("req:pacing_too_fast", str(fast["matched_signals"]))
        self.assertNotIn("req:pacing_too_slow", str(fast["matched_signals"]))
        self.assertNotIn("req:pacing,", str(fast["matched_signals"]))

        slow = classify_comment("Lecture is very slow, speed is too slow")
        self.assertEqual(slow["category"], "missing_or_request")
        self.assertIn("req:pacing_too_slow", str(slow["matched_signals"]))
        self.assertNotIn("req:pacing_too_fast", str(slow["matched_signals"]))

        eng_syl = classify_comment("Is Exercise 2.4 deleted from new NCERT or rationalised? Seems out of syllabus")
        self.assertEqual(eng_syl["category"], "missing_or_request")
        self.assertIn("req:syllabus_mismatch", str(eng_syl["matched_signals"]))

        hinglish_syl = classify_comment("Sir ye chapter syllabus me nahi hai, Ganita Prakash new book me hat gaya")
        self.assertEqual(hinglish_syl["category"], "missing_or_request")
        self.assertIn("req:syllabus_mismatch", str(hinglish_syl["matched_signals"]))

        old_ed = classify_comment("This is from old NCERT, not reduced for new edition?")
        self.assertEqual(old_ed["category"], "missing_or_request")
        self.assertIn("req:syllabus_mismatch", str(old_ed["matched_signals"]))

    def test_derive_request_subtags(self) -> None:
        self.assertEqual(derive_request_subtags(""), [])
        self.assertEqual(derive_request_subtags("req:question_mark"), [])
        self.assertEqual(derive_request_subtags("like:best,like:thank"), [])
        self.assertEqual(
            derive_request_subtags("req:question_mark,req:doubt,req:confused,req:samajh_nahi"),
            ["concept_confusion"],
        )
        self.assertEqual(
            derive_request_subtags(
                "req:explain,req:exercise_ref,req:pacing_too_fast,req:syllabus_mismatch,req:notes_or_pdf,like:easy"
            ),
            [
                "concept_confusion",
                "missing_example_or_pyq",
                "pacing_too_fast",
                "syllabus_mismatch",
                "notes_pdf_request",
            ],
        )
        self.assertEqual(
            derive_request_subtags("req:pacing_too_slow,req:quality_issue,req:mistake_or_error,req:next_part"),
            ["pacing_too_slow", "quality_issue", "mistake_or_error", "next_part"],
        )

    def test_query_db_readonly_and_subtags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ws2_query.db"
            with ResearchDB(db_path) as db:
                db.upsert_track("class_9_maths", {"queries": ["test"]})
                db.upsert_channel({"channel_id": "UC1", "title": "Ch1"})
                db.upsert_video(
                    {
                        "video_id": "v1",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "Polynomials One Shot",
                        "duration_sec": 3600,
                        "view_count": 1000,
                    }
                )
                c1 = classify_comment("Please upload PDF notes and explain Q5, samajh nahi aaya", like_count=100)
                c2 = classify_comment("Is this deleted from new NCERT?", like_count=1)
                c3 = classify_comment("Why?", like_count=20)
                c4 = classify_comment("Best explanation thanks!", like_count=500)
                db.replace_video_comments(
                    "v1",
                    [
                        {"comment_id": "c1", "text": "Please upload PDF notes and explain Q5, samajh nahi aaya", "like_count": 100, **c1},
                        {"comment_id": "c2", "text": "Is this deleted from new NCERT?", "like_count": 1, **c2},
                        {"comment_id": "c3", "text": "Why?", "like_count": 20, **c3},
                        {"comment_id": "c4", "text": "Best explanation thanks!", "like_count": 500, **c4},
                    ],
                )

            conn = query_connect(str(db_path))
            try:
                with self.assertRaises(sqlite3.OperationalError):
                    conn.execute("DELETE FROM comments WHERE comment_id = 'c1'")

                top_all = get_top_requests(conn, "class_9_maths", limit=10)
                self.assertEqual(len(top_all), 3)
                self.assertEqual(top_all[0]["request_subtags"], ["concept_confusion", "missing_example_or_pyq", "notes_pdf_request"])

                filtered = get_top_requests(conn, "class_9_maths", limit=1, subtag="syllabus_mismatch")
                self.assertEqual(len(filtered), 1)
                self.assertEqual(filtered[0]["text"], "Is this deleted from new NCERT?")
                self.assertEqual(filtered[0]["request_subtags"], ["syllabus_mismatch"])

                breakdown = get_subtag_breakdown(conn, "class_9_maths")
                self.assertEqual(breakdown["track_id"], "class_9_maths")
                self.assertEqual(breakdown["total_request_comments"], 3)
                self.assertEqual(breakdown["untagged_request_comments"], 1)
                self.assertEqual(breakdown["subtags"]["concept_confusion"], 1)
                self.assertEqual(breakdown["subtags"]["syllabus_mismatch"], 1)
                self.assertEqual(breakdown["subtags"]["notes_pdf_request"], 1)
                self.assertEqual(breakdown["subtags"]["pacing_too_fast"], 0)
            finally:
                conn.close()

    def test_reclassify_comments_zero_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ws2_reclassify.db"
            with ResearchDB(db_path) as db:
                db.upsert_track("class_9_maths", {"queries": ["test"]})
                db.upsert_channel({"channel_id": "UC1", "title": "Ch1"})
                db.upsert_video(
                    {
                        "video_id": "v1",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "Linear Equations",
                    }
                )
                db.replace_video_comments(
                    "v1",
                    [
                        {
                            "comment_id": "legacy_fast",
                            "text": "Sir you are teaching too fast",
                            "like_count": 10,
                            "category": "missing_or_request",
                            "matched_signals": "req:pacing",
                            "signal_score": 4.062,
                        },
                        {
                            "comment_id": "legacy_syl",
                            "text": "Ye topic syllabus me nahi hai?",
                            "like_count": 2,
                            "category": "missing_or_request",
                            "matched_signals": "req:question_mark",
                            "signal_score": 2.216,
                        },
                    ],
                )

                first = reclassify_comments(db, track_id="class_9_maths")
                self.assertEqual(first["total_comments"], 2)
                self.assertEqual(first["updated_comments"], 2)
                self.assertEqual(first["subtags"]["pacing_too_fast"], 1)
                self.assertEqual(first["subtags"]["syllabus_mismatch"], 1)

                rows = {
                    r["comment_id"]: dict(r)
                    for r in db.conn.execute("SELECT comment_id, category, matched_signals FROM comments").fetchall()
                }
                self.assertEqual(rows["legacy_fast"]["matched_signals"], "req:pacing_too_fast")
                self.assertIn("req:syllabus_mismatch", rows["legacy_syl"]["matched_signals"])

                second = reclassify_comments(db, track_id="class_9_maths")
                self.assertEqual(second["updated_comments"], 0)
                self.assertEqual(second["unchanged_comments"], 2)

    def test_migrations_idempotent_on_real_db_copy(self) -> None:
        import shutil
        from src.db import SCHEMA_VERSION, run_migrations

        real_db = Path(__file__).resolve().parent.parent / "data" / "dbs" / "class_7_maths.db"
        self.assertTrue(real_db.exists())
        with tempfile.TemporaryDirectory() as tmp:
            copy_path = Path(tmp) / "class_7_copy.db"
            shutil.copy2(real_db, copy_path)
            with ResearchDB(copy_path) as db:
                ver = int(db.conn.execute("PRAGMA user_version;").fetchone()[0])
                self.assertEqual(ver, SCHEMA_VERSION)
                tables = {
                    r[0]
                    for r in db.conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                self.assertIn("video_chapters", tables)
                # Existing rows preserved intact.
                v_count = int(db.conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0])
                self.assertGreater(v_count, 0)
                # Re-running migrations is a safe no-op.
                self.assertEqual(run_migrations(db.conn), SCHEMA_VERSION)

    def test_derived_video_packaging_metrics(self) -> None:
        import query_db

        self.assertEqual(query_db.duration_bucket(120), "<5m")
        self.assertEqual(query_db.duration_bucket(600), "5-15m")
        self.assertEqual(query_db.duration_bucket(1200), "15-30m")
        self.assertEqual(query_db.duration_bucket(2400), "30-60m")
        self.assertEqual(query_db.duration_bucket(3600), "1h+")
        self.assertEqual(
            query_db.thumbnail_url("IMnSIaPcqiE"),
            "https://i.ytimg.com/vi/IMnSIaPcqiE/hqdefault.jpg",
        )
        self.assertEqual(
            query_db.compute_views_per_day(1000, "2026-12-15T00:00:00+00:00", "2026-12-25T00:00:00+00:00"),
            100.0,
        )
        # Same-day video floors at 1.0 day.
        self.assertEqual(
            query_db.compute_views_per_day(500, "2026-12-25T00:00:00+00:00", "2026-12-25T06:00:00+00:00"),
            500.0,
        )
        patterns = query_db.extract_title_patterns(
            "Polynomials Class 9 One Shot | Full Chapter | NCERT Solutions & PYQ"
        )
        self.assertIn("one_shot", patterns)
        self.assertIn("full_chapter", patterns)
        self.assertIn("ncert_solutions", patterns)
        self.assertIn("pyq", patterns)

    def test_retry_no_captions_skips_ok_and_error(self) -> None:
        cfg_path = Path(__file__).resolve().parent.parent / "config" / "tracks.yaml"
        tracks_cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["tracks"]
        self.assertGreaterEqual(len(tracks_cfg), 8)
        for phys in ("class_7_physics", "class_8_physics", "class_9_physics", "class_10_physics"):
            self.assertIn(phys, tracks_cfg)
        for tid, tcfg in tracks_cfg.items():
            self.assertEqual(
                tcfg["transcript_langs"],
                ["en", "en-IN", "hi", "hi-IN"],
                f"Expected hi-IN in transcript_langs for {tid}",
            )

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "ws4_retry.db"
            with ResearchDB(db_path) as db:
                db.upsert_track("class_9_maths", {"queries": ["test"]})
                db.upsert_channel({"channel_id": "UC1", "title": "Ch1"})
                for vid, views in [("vid_ok", 300), ("vid_err", 200), ("vid_nocap", 100)]:
                    db.upsert_video(
                        {
                            "video_id": vid,
                            "channel_id": "UC1",
                            "track_id": "class_9_maths",
                            "title": f"Video {vid}",
                            "duration_sec": 600,
                            "view_count": views,
                        }
                    )
                db.upsert_transcript("vid_ok", status="ok", full_text="already fetched")
                db.upsert_transcript("vid_err", status="error", error="network fail")
                db.upsert_transcript("vid_nocap", status="no_captions", error="none")

                self.assertEqual(
                    db.get_video_ids_by_transcript_status("class_9_maths", ["ok", "error"]),
                    {"vid_ok", "vid_err"},
                )
                self.assertEqual(
                    db.get_video_ids_by_transcript_status("class_9_maths", ["no_captions"]),
                    {"vid_nocap"},
                )

                called_ids = []

                def fake_fetch(session, video_id, preferred_langs):
                    called_ids.append((video_id, list(preferred_langs)))
                    return {
                        "status": "ok",
                        "source": "innertube_android",
                        "language": "hi-IN",
                        "is_generated": True,
                        "segments": [{"start": 0.0, "duration": 4.0, "text": "namaste students"}],
                        "error": "",
                    }

                with patch("src.transcripts.fetch_video_transcript", side_effect=fake_fetch):
                    res = run_transcripts(
                        db,
                        "class_9_maths",
                        {"transcript_langs": ["en", "en-IN", "hi", "hi-IN"], "chunk_minutes": 10},
                        refresh=False,
                        retry_no_captions=True,
                        sleep_sec=0,
                    )

                self.assertEqual(called_ids, [("vid_nocap", ["en", "en-IN", "hi", "hi-IN"])])
                self.assertEqual(res["ok"], 1)
                self.assertEqual(res["skipped"], 2)
                self.assertEqual(res["no_captions"], 0)
                self.assertEqual(res["errors"], 0)
                row = db.conn.execute(
                    "SELECT status, language FROM transcripts WHERE video_id = 'vid_nocap'"
                ).fetchone()
                self.assertEqual(row["status"], "ok")
                self.assertEqual(row["language"], "hi-IN")

    def test_chapter_tagger_and_coverage(self) -> None:
        import query_db
        from src.chapter_tagger import load_chapters_config, tag_track_chapters

        cfg = load_chapters_config(Path(__file__).resolve().parent.parent / "config" / "chapters.yaml")
        self.assertIn("class_9_maths", cfg["tracks"])
        self.assertIn("class_10_maths", cfg["tracks"])

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "test.db"
            with ResearchDB(db_path) as db:
                db.upsert_track("class_9_maths", {"queries": []})
                db.upsert_channel({"channel_id": "UC1", "title": "Ch"})
                db.upsert_video(
                    {
                        "video_id": "v_single",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "Polynomials Class 9 One Shot Ganita Prakash",
                        "published_at": "2026-12-15T00:00:00+00:00",
                        "view_count": 2000,
                    }
                )
                db.upsert_video(
                    {
                        "video_id": "v_multi",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "Lines and Angles + Triangles Marathon Class 9",
                        "published_at": "2026-12-20T00:00:00+00:00",
                        "view_count": 1000,
                    }
                )
                db.upsert_video(
                    {
                        "video_id": "v_unmapped",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "How to score 95% in Maths Exam Strategy",
                        "view_count": 500,
                    }
                )
                db.upsert_transcript("v_single", status="ok", full_text="hello world")
                db.upsert_transcript("v_multi", status="no_captions", error="none")
                db.replace_video_comments(
                    "v_single",
                    [
                        {
                            "comment_id": "c1",
                            "text": "Doubt in factor theorem pls explain",
                            "like_count": 10,
                            "category": "missing_or_request",
                            "matched_signals": "req:doubt,req:explain",
                            "signal_score": 5.0,
                        }
                    ],
                )
                # Manual override should survive re-tagging.
                db.conn.execute(
                    """
                    INSERT INTO video_chapters (video_id, chapter_slug, syllabus_edition, match_source, confidence)
                    VALUES ('v_unmapped', 'statistics', 'manual_ed', 'manual', 1.0)
                    """
                )
                db.conn.commit()

                res = tag_track_chapters(db, "class_9_maths", cfg)
                self.assertEqual(res["total_videos"], 3)
                self.assertEqual(res["mapped_videos"], 2)
                self.assertEqual(res["unmapped_videos"], 1)
                self.assertEqual(res["multi_chapter_videos"], 1)

                manual_row = db.conn.execute(
                    "SELECT chapter_slug, match_source FROM video_chapters WHERE video_id='v_unmapped'"
                ).fetchone()
                self.assertEqual(manual_row["chapter_slug"], "statistics")
                self.assertEqual(manual_row["match_source"], "manual")

                cov = query_db.get_chapter_coverage(db.conn, "class_9_maths")
                self.assertEqual(cov["unmapped_videos"], 0)  # manual row covers v_unmapped
                self.assertEqual(cov["multi_chapter_videos"], 1)
                poly = next(c for c in cov["chapters"] if c["chapter_slug"] == "polynomials")
                self.assertEqual(poly["captions_ok"], 1)
                self.assertEqual(poly["request_comments"], 1)
                self.assertIn("ganita_prakash", poly["editions"])
                self.assertEqual(poly["top_subtags"]["concept_confusion"], 1)

    def test_parse_suggest_payload(self) -> None:
        from src.autocomplete import parse_suggest_payload

        self.assertEqual(
            parse_suggest_payload(
                ["class 9 maths", ["class 9 maths one shot", "  class 9 maths ncert ", "class 9 maths one shot", "", 42]]
            ),
            ["class 9 maths one shot", "class 9 maths ncert"],
        )
        self.assertEqual(
            parse_suggest_payload('["q", ["alpha", "beta"]]'),
            ["alpha", "beta"],
        )
        self.assertEqual(parse_suggest_payload(b'["q", ["gamma"]]'), ["gamma"])
        self.assertEqual(parse_suggest_payload(None), [])
        self.assertEqual(parse_suggest_payload({}), [])
        self.assertEqual(parse_suggest_payload([]), [])
        self.assertEqual(parse_suggest_payload(["only_query"]), [])
        self.assertEqual(parse_suggest_payload(["q", "not-a-list"]), [])
        self.assertEqual(parse_suggest_payload("{invalid-json"), [])

    def test_capture_track_autocomplete_mocked_and_fallback(self) -> None:
        import json
        from unittest.mock import MagicMock

        import requests

        from src.autocomplete import SUGGEST_URL, capture_track_autocomplete

        chapters_cfg = {
            "tracks": {
                "class_9_maths": {
                    "chapters": [
                        {"slug": "number_systems", "queries": ["Class 9 Number System"]},
                        {"slug": "polynomials", "queries": ["Class 9 Polynomials"]},
                    ]
                }
            }
        }
        tracks_cfg = {
            "tracks": {
                "class_7_maths": {
                    "queries": ["Class 7 Maths NCERT"],
                }
            }
        }

        calls = []

        def fake_get(url, params=None, timeout=None):
            calls.append((url, dict(params or {})))
            q = (params or {}).get("q", "")
            if "ncert" in q.lower() and "Number System" in q:
                raise requests.ConnectionError("transient network failure")
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            resp.json.return_value = [
                q,
                [f"{q} lecture", f"{q} important", "shared suggestion"],
            ]
            return resp

        mock_session = MagicMock(spec=requests.Session)
        mock_session.get.side_effect = fake_get

        with tempfile.TemporaryDirectory() as tmp:
            exports_root = Path(tmp) / "exports"

            # Dry-run should not call HTTP or write files.
            dry = capture_track_autocomplete(
                "class_9_maths",
                chapters_config=chapters_cfg,
                tracks_config=tracks_cfg,
                exports_root=exports_root,
                modifiers=("", "ncert"),
                limit_chapters=1,
                dry_run=True,
                session=mock_session,
            )
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["chapters_count"], 1)
            self.assertEqual(dry["seed_count"], 2)
            self.assertEqual(len(calls), 0)
            self.assertFalse((exports_root / "class_9_maths" / "autocomplete.json").exists())

            # Full capture with mocked HTTP + graceful network error handling.
            with self.assertLogs("src.autocomplete", level="WARNING"):
                res = capture_track_autocomplete(
                    "class_9_maths",
                    chapters_config=chapters_cfg,
                    tracks_config=tracks_cfg,
                    exports_root=exports_root,
                    modifiers=("", "ncert"),
                    sleep_sec=0.0,
                    session=mock_session,
                )

            self.assertEqual(res["track_id"], "class_9_maths")
            self.assertEqual(res["seed_count"], 4)
            self.assertEqual(res["errors"], 1)
            self.assertTrue(all(u == SUGGEST_URL for u, _ in calls))
            self.assertTrue(all(p["client"] == "firefox" and p["ds"] == "yt" and p["gl"] == "IN" for _, p in calls))

            out_file = exports_root / "class_9_maths" / "autocomplete.json"
            self.assertTrue(out_file.exists())
            disk = json.loads(out_file.read_text(encoding="utf-8"))
            self.assertEqual(set(disk.keys()), {"track_id", "fetched_at", "seed_count", "chapters"})
            self.assertEqual(disk["track_id"], "class_9_maths")
            self.assertEqual(disk["seed_count"], 4)
            self.assertEqual(
                disk["chapters"]["number_systems"],
                sorted([
                    "Class 9 Number System important",
                    "Class 9 Number System lecture",
                    "shared suggestion",
                ]),
            )
            self.assertEqual(
                disk["chapters"]["polynomials"],
                sorted([
                    "Class 9 Polynomials important",
                    "Class 9 Polynomials lecture",
                    "Class 9 Polynomials ncert important",
                    "Class 9 Polynomials ncert lecture",
                    "shared suggestion",
                ]),
            )

            # Fallback to tracks.yaml when track has no chapters in chapters.yaml.
            fb = capture_track_autocomplete(
                "class_7_maths",
                chapters_config=chapters_cfg,
                tracks_config=tracks_cfg,
                exports_root=exports_root,
                modifiers=("", "one shot"),
                sleep_sec=0.0,
                session=mock_session,
            )
            self.assertEqual(fb["seed_count"], 2)
            self.assertIn("general", fb["chapters"])
            self.assertTrue((exports_root / "class_7_maths" / "autocomplete.json").exists())

    def test_question_miner_and_promote_top_channels(self) -> None:
        import json
        from src.question_miner import classify_format_bucket, run_question_mining

        self.assertEqual(classify_format_bucket(45, "Quick Trick"), "short")
        self.assertEqual(classify_format_bucket(95, "Maths #shorts trick"), "short")
        self.assertEqual(classify_format_bucket(180, "Ex 2.5 Q4 Solution"), "micro")
        self.assertEqual(classify_format_bucket(1200, "Polynomials One Shot"), "long")

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "qminer.db"
            exports_root = Path(tmp) / "exports"
            with ResearchDB(db_path) as db:
                db.upsert_track("class_9_maths", {"queries": ["Class 9 Maths"]})
                for idx in range(1, 5):
                    db.upsert_channel({"channel_id": f"UC{idx}", "title": f"Channel {idx}"})
                db.replace_track_channels(
                    "class_9_maths",
                    [
                        {"channel_id": "UC1", "role": "top", "rank": 1, "relevance_score": 100.0},
                        {"channel_id": "UC2", "role": "similar", "rank": 2, "relevance_score": 90.0},
                        {"channel_id": "UC3", "role": "similar", "rank": 3, "relevance_score": 80.0},
                        {"channel_id": "UC4", "role": "similar", "rank": 4, "relevance_score": 70.0},
                    ],
                )
                promoted = db.promote_top_channels("class_9_maths", 3)
                self.assertEqual(promoted, 2)
                self.assertEqual(len(db.get_track_channels("class_9_maths", role="top")), 3)

                db.upsert_video(
                    {
                        "video_id": "vid_long",
                        "channel_id": "UC1",
                        "track_id": "class_9_maths",
                        "title": "Class 9 Maths Polynomials | RD Sharma & NCERT Exemplar Important Questions",
                        "description": "Covers Case Study and HOTS questions.",
                        "duration_sec": 3600,
                        "view_count": 50000,
                        "like_count": 2000,
                        "comment_count": 100,
                        "tags": ["class 9", "rd sharma"],
                    }
                )
                db.upsert_video(
                    {
                        "video_id": "vid_short",
                        "channel_id": "UC2",
                        "track_id": "class_9_maths",
                        "title": "Factorisation Trick in 30 seconds #shorts",
                        "description": "",
                        "duration_sec": 45,
                        "view_count": 120000,
                        "like_count": 5000,
                        "comment_count": 50,
                        "tags": ["shorts"],
                    }
                )
                db.replace_video_comments(
                    "vid_long",
                    [
                        {
                            "comment_id": "c1",
                            "author": "Student1",
                            "text": "Sir please solve RS Aggarwal and Oswaal sample paper questions too!",
                            "like_count": 42,
                            "category": "missing_or_request",
                            "matched_signals": "req:please_action",
                            "signal_score": 5.5,
                        },
                        {
                            "comment_id": "c2",
                            "author": "Student2",
                            "text": "Please make Assertion Reason and Case Based video for Triangles",
                            "like_count": 18,
                            "category": "missing_or_request",
                            "matched_signals": "req:please_action",
                            "signal_score": 4.9,
                        },
                    ],
                )

                res = run_question_mining(
                    db,
                    "class_9_maths",
                    {"base_query": "class 9 maths"},
                    taxonomy_path=Path(__file__).resolve().parent.parent / "config" / "question_taxonomy.yaml",
                    exports_root=exports_root,
                    fetch_autocomplete=False,
                )
                self.assertEqual(res["overview"]["videos_scanned"], 2)
                self.assertEqual(res["overview"]["formats"]["long"], 1)
                self.assertEqual(res["overview"]["formats"]["short"], 1)
                self.assertTrue((exports_root / "class_9_maths" / "question_research.json").exists())
                self.assertTrue((exports_root / "class_9_maths" / "question_research.md").exists())
                rollup = json.loads((exports_root / "class_9_maths" / "question_research.json").read_text(encoding="utf-8"))
                book_slugs = {b["slug"] for b in rollup["books_summary"]}
                self.assertIn("rd_sharma", book_slugs)
                self.assertIn("ncert_exemplar", book_slugs)
                self.assertIn("rs_aggarwal", book_slugs)
                self.assertIn("oswaal", book_slugs)
                qtype_slugs = {q["slug"] for q in rollup["question_types_summary"]}
                self.assertIn("case_study", qtype_slugs)
                self.assertIn("assertion_reason", qtype_slugs)
                self.assertIn("trick_shortcut", qtype_slugs)

    def test_ws7_gap_discovery_planning_and_dry_run(self) -> None:
        import json
        from io import StringIO
        from unittest.mock import patch
        import run_pipeline
        from src.discover import load_chapter_queries, plan_gap_discovery

        chapters_path = Path(__file__).resolve().parent.parent / "config" / "chapters.yaml"
        queries = load_chapter_queries("class_10_maths", "introduction_to_trigonometry", chapters_path=chapters_path)
        self.assertGreaterEqual(len(queries), 2)

        with self.assertRaises(ValueError):
            load_chapter_queries("class_10_maths", "nonexistent_chapter_slug", chapters_path=chapters_path)

        capped = plan_gap_discovery(["q1", "q2", "q3"], max_quota_units=200, use_api=True)
        self.assertEqual(capped["selected_queries"], ["q1", "q2"])
        self.assertEqual(capped["skipped_queries"], ["q3"])
        self.assertEqual(capped["estimated_quota_units"], 200)

        zero_quota = plan_gap_discovery(["q1", "q2", "q3"], max_quota_units=100, use_api=False)
        self.assertEqual(zero_quota["selected_queries"], ["q1", "q2", "q3"])
        self.assertEqual(zero_quota["estimated_quota_units"], 0)

        buf = StringIO()
        with patch("sys.stdout", buf):
            rc = run_pipeline.main([
                "--track", "class_10_maths",
                "--stages", "discover",
                "--chapter", "introduction_to_trigonometry",
                "--max-quota-units", "100",
                "--dry-run",
            ])
        self.assertEqual(rc, 0)
        payload = json.loads(buf.getvalue())
        self.assertTrue(payload["dry_run"])
        self.assertEqual(payload["chapter"], "introduction_to_trigonometry")
        self.assertEqual(len(payload["selected_queries"]), 1)
        self.assertEqual(payload["estimated_quota_units"], 100)

class PhysicsTrackConfigTests(unittest.TestCase):
    def test_physics_tracks_and_filters(self):
        import yaml
        from src.discover import matches_track
        import re
        with open("config/tracks.yaml", encoding="utf-8") as f:
            cfg = yaml.safe_load(f)["tracks"]
        for c in (7, 8, 9, 10):
            self.assertIn(f"class_{c}_physics", cfg)
        t = cfg["class_9_physics"]
        g = [re.compile(p, re.I) for p in t["grade_patterns"]]
        s = [re.compile(p, re.I) for p in t["subject_patterns"]]
        o = [re.compile(p, re.I) for p in t["other_grade_patterns"]]
        self.assertTrue(matches_track("Class 9 Physics Motion one shot", g, s, o))
        self.assertFalse(matches_track("Class 9 NCERT Science Atoms and Molecules", g, s, o))
        self.assertFalse(matches_track("Class 9 Maths by Physics Wallah", g, s, o))
        t10 = cfg["class_10_physics"]
        g10 = [re.compile(p, re.I) for p in t10["grade_patterns"]]
        s10 = [re.compile(p, re.I) for p in t10["subject_patterns"]]
        o10 = [re.compile(p, re.I) for p in t10["other_grade_patterns"]]
        self.assertTrue(matches_track("Class 10 Physics Electricity one shot", g10, s10, o10))
        self.assertFalse(matches_track("Class 10 Life Processes NCERT Biology", g10, s10, o10))
        self.assertFalse(matches_track("Score 80/80 CRISP BIOLOGY One Shot Class 10th PhysicsWallah", g10, s10, o10))

class ScienceTrackConfigTests(unittest.TestCase):
    def test_science_tracks_and_filters(self):
        import re
        from src.discover import matches_track
        cfg_path = Path(__file__).resolve().parent.parent / "config" / "tracks.yaml"
        chap_path = Path(__file__).resolve().parent.parent / "config" / "chapters.yaml"
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))["tracks"]
        chap_cfg = yaml.safe_load(chap_path.read_text(encoding="utf-8"))["tracks"]
        for c in (10, 9, 8, 7):
            tid = f"class_{c}_science"
            self.assertIn(tid, cfg)
            self.assertIn(tid, chap_cfg)
            t = cfg[tid]
            g = [re.compile(p, re.I) for p in t["grade_patterns"]]
            s = [re.compile(p, re.I) for p in t["subject_patterns"]]
            o = [re.compile(p, re.I) for p in t["other_grade_patterns"]]
            ex = [re.compile(p, re.I) for p in t.get("exclude_patterns", [])]
            self.assertTrue(matches_track(f"Class {c} Science Full Chapter NCERT One Shot", g, s, o, ex))
            self.assertFalse(matches_track(f"Class {c} Maths by Physics Wallah", g, s, o, ex))
            self.assertFalse(matches_track(f"Class {c} NCERT History SST One Shot", g, s, o, ex))
            self.assertFalse(matches_track(f"Understanding Social Science Class {c}th One Shot", g, s, o, ex))
            self.assertFalse(matches_track(f"Class {c} Political Science Chapter 1", g, s, o, ex))
            self.assertFalse(matches_track(f"Class {c} ICSE Physics Chapter 1", g, s, o, ex))

class ChannelGapsAndReportTests(unittest.TestCase):
    def test_channel_gaps_maps_ganita_manjari_and_formats(self):
        from src.channel_gaps import analyze_channel_gaps
        root = Path(__file__).resolve().parent.parent
        tracks_cfg = yaml.safe_load((root / "config" / "tracks.yaml").read_text(encoding="utf-8"))["tracks"]
        chapters_cfg = yaml.safe_load((root / "config" / "chapters.yaml").read_text(encoding="utf-8"))["tracks"]
        catalog = {
            "handle": "@motionpadhai",
            "playlists": [{"id": "PL1", "title": "Class 9 Maths Chapter 1: Orienting Yourself (Coordinate Geometry) | NCERT Ganita Manjari"}],
            "videos": [
                {"id": "v1", "title": "Coordinates Quick Practice & Test Intro | Class 9 Maths Ch 1 L08", "duration": 58},
                {"id": "v2", "title": "Class 9 Maths Ch 2 One-Shot Revision | Linear Polynomials", "duration": 596},
            ],
            "shorts": [{"id": "s1", "title": "Distance Between Two Points | Class 9 Maths #shorts"}],
        }
        res = analyze_channel_gaps(
            catalog,
            tracks_cfg=tracks_cfg,
            chapters_cfg=chapters_cfg,
            exports_root=root / "data" / "exports",
        )
        self.assertEqual(res["summary"]["chapters_covered"], 2)
        cg = next(c for c in res["chapters"] if c["track_id"] == "class_9_maths" and c["chapter_slug"] == "coordinate_geometry")
        self.assertEqual(cg["formats"]["quick_test"], 1)
        self.assertEqual(cg["formats"]["short"], 1)
        poly = next(c for c in res["chapters"] if c["track_id"] == "class_9_maths" and c["chapter_slug"] == "polynomials")
        self.assertEqual(poly["formats"]["one_shot"], 1)


if __name__ == "__main__":
    unittest.main()
