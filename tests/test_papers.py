import unittest

from src.papers_fetcher import (
    discover_source_entries,
    infer_academic_year,
    infer_class,
    infer_exam_type,
    infer_priority,
    infer_subject,
)
from src.papers_parser import detect_diagram_redraw_spec, parse_paper_blueprint


class TestPapersFetcher(unittest.TestCase):
    def test_infer_class_and_subject(self):
        self.assertEqual(infer_class("https://edustud.nic.in/edu/PracticePaper26_27/9/Math_EM.pdf", "", [7, 8, 9, 10]), 9)
        self.assertEqual(infer_class("https://www.cbse.gov.in/cbsenew/question-paper/2025/X/Science.pdf", "", [10]), 10)
        self.assertEqual(infer_class("https://www.cbse.gov.in/cbsenew/question-paper/2025/XII/Physics.pdf", "", [10]), 12)
        self.assertEqual(infer_subject("https://example.com/Maths-Standard-SQP.pdf", ""), "mathematics")
        self.assertEqual(infer_subject("https://example.com/SocialScience-SQP.pdf", ""), "social_science")
        self.assertEqual(infer_subject("https://example.com/HomeScience-SQP.pdf", ""), "home_science")
        self.assertEqual(infer_subject("https://example.com/Science-SQP.pdf", ""), "science")

    def test_infer_year_exam_type_and_priority(self):
        self.assertEqual(infer_academic_year("https://cbseacademic.nic.in/web_material/SQP/ClassX_2025_26/Math-SQP.pdf", "", "unknown"), "2025-26")
        self.assertEqual(infer_academic_year("https://www.cbse.gov.in/cbsenew/question-paper/2025/X/1_eng.pdf", "", "unknown"), "2024-25")
        self.assertEqual(infer_exam_type("https://example.com/Science-MS.pdf", "MS", "sqp"), "marking_scheme")
        self.assertEqual(infer_exam_type("https://example.com/Mathematics-PQ.pdf", "APQ", "sqp"), "apq")
        self.assertEqual(infer_exam_type("https://example.com/Sahodaya_Set1.pdf", "", "sqp"), "pre_board")
        self.assertEqual(infer_priority("2025-26", "low"), "high")
        self.assertEqual(infer_priority("2018-19", "high"), "low")

    def test_discover_source_entries_filters_classes_and_sets_redraw_mode(self):
        html = """
        <a href="PracticePaper26_27/6/Math.pdf">Class 6 Math</a>
        <a href="PracticePaper26_27/8/Science_EM.pdf">Class 8 Science</a>
        <a href="PracticePaper26_27/10/Maths_EM.pdf">Class 10 Maths</a>
        <a href="PracticePaper26_27/10/Maths_EM.pdf">Duplicate</a>
        """
        src = {
            "id": "edustud_2026_27",
            "name": "Delhi DoE 2026-27",
            "tier": "official",
            "classes": [7, 8, 9, 10],
            "academic_year": "2026-27",
            "exam_type": "practice_paper",
            "priority": "high",
            "index_url": "https://edustud.nic.in/edu/PracticePaper26_27.html",
        }
        entries = discover_source_entries(src, html, target_classes={7, 8, 9, 10})
        self.assertEqual(len(entries), 2)
        self.assertEqual({e["class"] for e in entries}, {8, 10})
        self.assertTrue(all(e["diagram_mode"] == "redraw_spec_only" for e in entries))


class TestPapersParser(unittest.TestCase):
    def test_detect_diagram_redraw_spec_never_crops(self):
        spec = detect_diagram_redraw_spec("In the given fig. 2, find the resistance in the circuit shown below.")
        self.assertTrue(spec["needs_diagram_redraw"])
        self.assertIn("circuit", spec["diagram_types"])
        self.assertIn("geometry_figure", spec["diagram_types"])
        self.assertEqual(spec["diagram_spec_status"], "pending")

        clean = detect_diagram_redraw_spec("Find the roots of the quadratic equation x^2 - 5x + 6 = 0.")
        self.assertFalse(clean["needs_diagram_redraw"])
        self.assertEqual(clean["diagram_spec_status"], "not_required")

    def test_parse_paper_blueprint_checksum_and_archetypes(self):
        sample = """
        Sample Question Paper Class X Mathematics
        Time Allowed: 3 Hours    Maximum Marks: 10
        SECTION A
        1. If x = 2, find 3x + 1. (a) 5 (b) 7 (c) 8 (d) 9 [1]
        2. Assertion (A): 2 is prime. Reason (R): It has two factors. [1]
        SECTION B
        3. In the given figure, find angle ABC. OR Find angle XYZ. (3 marks)
        SECTION C
        4. Case Study: Read the following passage and answer the questions below. (5 marks)
        """
        bp = parse_paper_blueprint(sample, {"id": "test_paper"})
        self.assertFalse(bp["allow_cropped_images"])
        self.assertEqual(bp["diagram_mode"], "redraw_spec_only")
        self.assertEqual(bp["total_marks"], 10)
        self.assertEqual(bp["duration_minutes"], 180)
        self.assertEqual(bp["sections"], ["A", "B", "C"])
        self.assertEqual(bp["question_count"], 4)
        self.assertEqual(bp["parsed_marks_sum"], 10)
        self.assertTrue(bp["numbering_contiguous"])
        self.assertEqual(bp["verification_status"], "verified_checksum")
        self.assertEqual(bp["diagram_redraw_count"], 1)
        self.assertEqual(bp["archetype_counts"]["mcq"], 1)
        self.assertEqual(bp["archetype_counts"]["assertion_reason"], 1)
        self.assertEqual(bp["archetype_counts"]["case_study"], 1)

    def test_parse_section_rules_and_table_rows_backfill_marks(self):
        header = """
        Sample Question Paper Class X Mathematics
        Time Allowed: 3 Hrs. Maximum Marks : 20
        General Instructions:
        1. Section A has 2 questions carrying 5 marks each.
        2. Section B has 2 questions carrying 5 marks each.
        SECTION A
        SECTION B
        """
        rows = [
            {"q_num": 1, "body": "Find HCF of 6 and 9. (a) 1 (b) 3 (c) 6 (d) 9", "marks": None},
            {"q_num": 2, "body": "Assertion (A): 5 is prime. Reason (R): Only two factors.", "marks": None},
            {"q_num": 3, "body": "In the adjoining figure, find angle AOB.", "marks": 5},
            {"q_num": 4, "body": "Solve 2x + 3 = 11 for x.", "marks": 5},
        ]
        bp = parse_paper_blueprint(header, {"id": "tbl_test"}, table_rows=rows)
        self.assertEqual(bp["question_count"], 4)
        self.assertEqual(bp["parsed_marks_sum"], 20)
        self.assertTrue(bp["numbering_contiguous"])
        self.assertEqual(bp["verification_status"], "verified_checksum")
        self.assertEqual(bp["diagram_redraw_count"], 1)

    def test_range_marks_backfill_and_no_and_gap_fill(self):
        sample = """
        Sample Question Paper Class X Science
        Time Allowed: 3 Hours    Maximum Marks: 20
        General Instructions:
        1. Question no. 1 to 2 are of 5 marks each.
        2. Question no. 3 to 4 are carrying 5 marks each.
        3. Questions 1 and 4 are of 2 marks each.
        1. First question text.
        2. Second question text.
        3. Third question text.
        4. Fourth question text.
        """
        bp = parse_paper_blueprint(sample, {"id": "range_test"})
        self.assertEqual([q["marks"] for q in bp["questions"]], [5, 5, 5, 5])
        self.assertEqual(bp["parsed_marks_sum"], 20)
        self.assertEqual(bp["verification_status"], "verified_checksum")

        non_seq = """
        Sample Question Paper Class X Science
        General Instructions:
        1. Question no. 1 and 4 are of 2 marks each.
        1. First question text.
        2. Second question text.
        3. Third question text.
        4. Fourth question text.
        """
        bp2 = parse_paper_blueprint(non_seq, {"id": "non_seq_test"})
        self.assertEqual([q["marks"] for q in bp2["questions"]], [None, None, None, None])



class TestPapersPairingAndVerify(unittest.TestCase):
    def test_pair_marking_schemes(self):
        from src.papers_fetcher import pair_marking_schemes

        entries = [
            {
                "id": "sqp_1",
                "source_id": "cbse_22_23",
                "class": 10,
                "subject": "mathematics",
                "academic_year": "2022-23",
                "exam_type": "sqp",
                "download_url": "https://example.com/Math-SQP.pdf",
            },
            {
                "id": "ms_1",
                "source_id": "cbse_22_23",
                "class": 10,
                "subject": "mathematics",
                "academic_year": "2022-23",
                "exam_type": "marking_scheme",
                "download_url": "https://example.com/Math-MS.pdf",
            },
        ]
        pair_marking_schemes(entries)
        self.assertEqual(entries[0]["paired_ms_id"], "ms_1")
        self.assertEqual(entries[0]["paired_ms_url"], "https://example.com/Math-MS.pdf")

    def test_verify_ai_cache_and_sympy_graceful(self):
        import tempfile
        from pathlib import Path
        from src.papers_verify_ai import _cache_key, save_ai_cache, sympy_verify_equation, verify_snippet_with_gemini

        sym = sympy_verify_equation("2*x + 2*x", "4*x")
        self.assertIn(sym["status"], {"verified_sympy", "sympy_unavailable"})

        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "ai_cache.json"
            snip = "Solve 2x + 3 = 7."
            key = _cache_key(snip, "models/gemini-flash-lite-latest")
            save_ai_cache({key: {"status": "verified_ai_free", "response": "{}"}}, cpath)
            res = verify_snippet_with_gemini(snip, cache_path=cpath)
            self.assertTrue(res["cached"])
            self.assertEqual(res["status"], "verified_ai_free")

    def test_pair_marking_schemes_skips_none_class_and_merge_refreshes_metadata(self):
        from src.papers_fetcher import merge_manifest, pair_marking_schemes

        entries = [
            {
                "id": "ms_none",
                "source_id": "s1",
                "class": None,
                "subject": "mathematics",
                "academic_year": "2024-25",
                "exam_type": "marking_scheme",
                "download_url": "https://example.com/ms-none.pdf",
                "priority": "high",
            },
            {
                "id": "sqp_ok",
                "source_id": "s1",
                "class": 10,
                "subject": "mathematics",
                "academic_year": "2024-25",
                "exam_type": "sqp",
                "download_url": "https://example.com/sqp.pdf",
                "priority": "high",
                "label": "Old Label",
                "status": "downloaded",
                "local_path": "data/papers/raw/x.pdf",
                "sha256": "abc123",
                "drive_file_id": "drv1",
            },
        ]
        pair_marking_schemes(entries)  # must not raise TypeError

        existing = {"entries": [entries[1]]}
        updated = dict(entries[1], label="Updated Label", status="discovered", local_path=None, sha256=None)
        merged = merge_manifest(existing, [updated])
        item = merged["entries"][0]
        self.assertEqual(item["label"], "Updated Label")
        self.assertEqual(item["status"], "downloaded")
        self.assertEqual(item["local_path"], "data/papers/raw/x.pdf")
        self.assertEqual(item["drive_file_id"], "drv1")

    def test_verify_ai_retries_on_http_429(self):
        import io
        import json
        import tempfile
        import urllib.error
        from pathlib import Path
        from unittest.mock import patch
        from src.papers_verify_ai import verify_snippet_with_gemini

        class FakeResp(io.BytesIO):
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        ok_body = json.dumps({
            "candidates": [{"content": {"parts": [{"text": '{"valid_question": true}'}]}}],
            "usageMetadata": {"totalTokenCount": 12},
        }).encode("utf-8")
        err_429 = urllib.error.HTTPError("https://example.com", 429, "Rate limit", {}, io.BytesIO(b""))

        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "ai_cache.json"
            with patch.dict("os.environ", {"GEMINI_API_KEY": "test-key"}), \
                 patch("src.papers_verify_ai.time.sleep") as mock_sleep, \
                 patch("src.papers_verify_ai.urllib.request.urlopen", side_effect=[err_429, FakeResp(ok_body)]) as mock_open:
                res = verify_snippet_with_gemini("Find x if 2x = 8.", cache_path=cpath, max_retries=2)
                self.assertEqual(res["status"], "verified_ai_free")
                self.assertEqual(mock_open.call_count, 2)
                mock_sleep.assert_called_once_with(2)


class TestPapersPatterns(unittest.TestCase):
    def test_tag_question_and_weighted_patterns(self):
        from src.papers_patterns import build_patterns_summary, tag_question_chapter

        taxonomy = {
            "class_10_maths": {
                "chapters": [
                    {"slug": "real_numbers", "title": "Real Numbers", "match_patterns": ["real\\s*numbers?"]},
                    {"slug": "probability", "title": "Probability", "match_patterns": ["\\bprobability\\b"]},
                ]
            }
        }
        self.assertEqual(tag_question_chapter("Given that sqrt(3) is irrational, prove 5+2sqrt(3) is irrational.", taxonomy["class_10_maths"]["chapters"]), "real_numbers")
        self.assertEqual(tag_question_chapter("Two dice are rolled simultaneously. Find probability of 6.", taxonomy["class_10_maths"]["chapters"]), "probability")
        self.assertEqual(tag_question_chapter("Write an essay on trees.", taxonomy["class_10_maths"]["chapters"]), "unmapped")

        bps = [
            {
                "class": 10,
                "subject": "mathematics",
                "exam_type": "sqp",
                "academic_year": "2024-25",
                "priority": "high",
                "verification_status": "verified_checksum",
                "question_count": 2,
                "total_marks": 5,
                "archetype_counts": {"mcq": 1, "subjective": 1},
                "questions": [
                    {"marks": 1, "snippet": "Two dice rolled. Find probability.", "needs_diagram_redraw": False},
                    {"marks": 4, "snippet": "Prove sqrt(2) is irrational.", "needs_diagram_redraw": False},
                ],
            }
        ]
        summary = build_patterns_summary(bps, taxonomy)
        self.assertEqual(summary["ai_tokens_used"], 0)
        self.assertEqual(len(summary["groups"]), 1)
        g = summary["groups"][0]
        self.assertEqual(g["unmapped_questions"], 0)
        self.assertEqual(g["chapter_heatmap"][0]["slug"], "real_numbers")
        self.assertEqual(g["chapter_heatmap"][0]["marks_share_pct"], 80.0)

    def test_class_10_science_taxonomy_tags_questions(self):
        from src.papers_patterns import load_chapter_taxonomy, tag_question_chapter

        taxonomy = load_chapter_taxonomy()
        self.assertIn("class_10_science", taxonomy)
        sci_chapters = taxonomy["class_10_science"]["chapters"]
        self.assertEqual(len(sci_chapters), 13)
        self.assertEqual(
            tag_question_chapter("A concave mirror forms a real image of magnification -2.", sci_chapters),
            "light_reflection_refraction",
        )
        self.assertEqual(
            tag_question_chapter("Calculate the equivalent resistance of two resistors in parallel using Ohm's law.", sci_chapters),
            "electricity",
        )
        self.assertEqual(
            tag_question_chapter("The change in colour of moist litmus paper is due to an acid.", sci_chapters),
            "acids_bases_salts",
        )
        self.assertEqual(
            tag_question_chapter("Name the hormone secreted by thyroid and explain reflex arc.", sci_chapters),
            "control_and_coordination",
        )

    def test_hindi_blueprints_excluded_from_patterns(self):
        from src.papers_patterns import build_patterns_summary

        taxonomy = {
            "class_10_science": {
                "chapters": [{"slug": "electricity", "title": "Electricity", "match_patterns": ["\\bresist"]}]
            }
        }
        bps = [
            {
                "class": 10,
                "subject": "science",
                "exam_type": "sqp",
                "language": "en",
                "verification_status": "verified_checksum",
                "question_count": 1,
                "total_marks": 5,
                "questions": [{"marks": 5, "snippet": "Calculate resistance.", "needs_diagram_redraw": False}],
            },
            {
                "class": 10,
                "subject": "science",
                "exam_type": "sqp",
                "language": "HI",
                "verification_status": "needs_review",
                "question_count": 1,
                "total_marks": 5,
                "questions": [{"marks": 5, "snippet": "प्रतिरोध की गणना करें।", "needs_diagram_redraw": False}],
            },
            {
                "class": 10,
                "subject": "science",
                "exam_type": "sqp",
                "verification_status": "hindi_medium_skip",
                "question_count": 1,
                "total_marks": 5,
                "questions": [{"marks": 5, "snippet": "प्रश्न।", "needs_diagram_redraw": False}],
            },
        ]
        summary = build_patterns_summary(bps, taxonomy)
        self.assertEqual(len(summary["groups"]), 1)
        g = summary["groups"][0]
        self.assertEqual(g["paper_count"], 1)
        self.assertEqual(g["total_questions_analyzed"], 1)
        self.assertEqual(g["unmapped_questions"], 0)


class TestPapersGenerator(unittest.TestCase):
    def test_extract_redraw_specs_and_generate_blueprints(self):
        from src.papers_generator import extract_redraw_specs, generate_practice_blueprints

        taxonomy = {
            "class_10_maths": {
                "chapters": [
                    {"slug": "triangles", "title": "Triangles", "match_patterns": ["\\btriangles?\\b"]},
                    {"slug": "circles", "title": "Circles", "match_patterns": ["\\bcircles?\\b"]},
                ]
            }
        }
        bps = [
            {
                "id": "p1",
                "download_url": "https://example.com/p1.pdf",
                "class": 10,
                "subject": "mathematics",
                "academic_year": "2025-26",
                "exam_type": "sqp",
                "questions": [
                    {
                        "q_num": 1,
                        "section": "A",
                        "marks": 3,
                        "archetype": "subjective",
                        "snippet": "In the given triangle ABC, find angle B.",
                        "needs_diagram_redraw": True,
                        "diagram_types": ["geometry_figure"],
                    },
                    {
                        "q_num": 2,
                        "section": "A",
                        "marks": 1,
                        "archetype": "mcq",
                        "snippet": "Find HCF of 6 and 9.",
                        "needs_diagram_redraw": False,
                        "diagram_types": [],
                    },
                ],
            }
        ]
        redraw = extract_redraw_specs(bps, taxonomy)
        self.assertEqual(redraw["ai_tokens_used"], 0)
        self.assertFalse(redraw["policy"]["allow_cropped_images"])
        self.assertEqual(redraw["policy"]["diagram_mode"], "redraw_spec_only")
        self.assertEqual(redraw["total_redraw_specs"], 1)
        self.assertEqual(redraw["specs"][0]["chapter_slug"], "triangles")
        self.assertEqual(redraw["specs"][0]["status"], "pending_original_svg")

        patterns = {
            "groups": [
                {
                    "class": 10,
                    "subject": "mathematics",
                    "exam_type": "sqp",
                    "paper_count": 2,
                    "years": ["2024-25", "2025-26"],
                    "avg_question_count": 10,
                    "avg_total_marks": 20,
                    "total_questions_analyzed": 20,
                    "redraw_spec_total": 4,
                    "latest_section_rules": {"A": {"count": 5, "marks_each": 1}, "B": {"count": 5, "marks_each": 3}},
                    "archetype_mix": [{"archetype": "mcq", "share_pct": 50.0}, {"archetype": "subjective", "share_pct": 50.0}],
                    "chapter_heatmap": [
                        {"slug": "triangles", "title": "Triangles", "marks_share_pct": 60.0},
                        {"slug": "circles", "title": "Circles", "marks_share_pct": 40.0},
                        {"slug": "unmapped", "title": "Unmapped", "marks_share_pct": 0.0},
                    ],
                }
            ]
        }
        gen = generate_practice_blueprints(patterns)
        self.assertEqual(gen["ai_tokens_used"], 0)
        self.assertEqual(gen["policy"]["content_mode"], "original_question_slots_only")
        self.assertFalse(gen["policy"]["allow_cropped_images"])
        tpl = gen["templates"][0]
        self.assertEqual(tpl["target_questions"], 10)
        self.assertEqual(tpl["target_marks"], 20)
        self.assertEqual(sum(c["target_marks"] for c in tpl["chapter_mark_targets"]), 20)
        self.assertEqual(sum(a["target_questions"] for a in tpl["archetype_targets"]), 10)
        self.assertEqual(tpl["recommended_original_diagrams"], 2)


class TestPostMergeReviewFixes(unittest.TestCase):
    def test_infer_exam_type_language_and_variant_pairing(self):
        from src.papers_fetcher import infer_exam_type, infer_language, infer_variant, pair_marking_schemes

        self.assertEqual(infer_exam_type("https://cbseacademic.nic.in/Science-MS_hi.pdf", "", "sqp"), "marking_scheme")
        self.assertEqual(infer_language("https://cbseacademic.nic.in/Science-MS_hi.pdf", ""), "hi")
        self.assertEqual(infer_language("https://ncert.nic.in/textbook/pdf/(hindi)/jemh.pdf", "Exemplar"), "hi")
        self.assertEqual(infer_exam_type("https://ncert.nic.in/exemplar/ans.pdf", "Answers", "exemplar"), "answer_key")
        self.assertEqual(infer_exam_type("https://ncert.nic.in/exemplar/ans.pdf", "उत्तरमाला", "exemplar"), "answer_key")
        self.assertEqual(infer_exam_type("https://ncert.nic.in/exemplar/unit1.pdf", "Sample Question Paper Unit", "exemplar"), "exemplar")
        self.assertEqual(infer_variant("https://example.com/MathsStandardVIC-SQP.pdf", ""), "standard_vic")
        self.assertEqual(infer_variant("https://example.com/MathsBasic-SQP.pdf", ""), "basic")

        entries = [
            {"id": "std_sqp", "source_id": "s", "class": 10, "subject": "mathematics", "academic_year": "2024-25", "exam_type": "sqp", "download_url": "https://x/MathsStandard-SQP.pdf", "label": ""},
            {"id": "bas_sqp", "source_id": "s", "class": 10, "subject": "mathematics", "academic_year": "2024-25", "exam_type": "sqp", "download_url": "https://x/MathsBasic-SQP.pdf", "label": ""},
            {"id": "std_ms", "source_id": "s", "class": 10, "subject": "mathematics", "academic_year": "2024-25", "exam_type": "marking_scheme", "download_url": "https://x/MathsStandard-MS.pdf", "label": ""},
            {"id": "bas_ms", "source_id": "s", "class": 10, "subject": "mathematics", "academic_year": "2024-25", "exam_type": "marking_scheme", "download_url": "https://x/MathsBasic-MS.pdf", "label": ""},
        ]
        pair_marking_schemes(entries)
        self.assertEqual(entries[0]["paired_ms_id"], "std_ms")
        self.assertEqual(entries[1]["paired_ms_id"], "bas_ms")

    def test_parser_sets_hindi_language_and_redraw_skips_hindi(self):
        from src.papers_generator import extract_redraw_specs

        hi_text = (
            "1. उस समूह का चयन करें जिसमें सभी जीवों के पोषण का तरीका समान हो। सही विकल्प चुनिए।\n"
            "2. दिए गए चित्र को ध्यानपूर्वक देखें और संबंधित प्रश्नों के संक्षिप्त उत्तर अपनी उत्तर-पुस्तिका में लिखें।"
        )
        bp = parse_paper_blueprint(hi_text, {"id": "hi_test"})
        self.assertEqual(bp["language"], "hi")
        self.assertEqual(bp["verification_status"], "hindi_medium_skip")

        redraw = extract_redraw_specs(
            [
                {
                    "id": "hi_paper",
                    "class": 10,
                    "subject": "science",
                    "language": "hi",
                    "verification_status": "hindi_medium_skip",
                    "questions": [{"q_num": 1, "needs_diagram_redraw": True, "snippet": "चित्र देखें", "diagram_types": ["generic_figure"]}],
                },
                {
                    "id": "en_paper",
                    "class": 10,
                    "subject": "science",
                    "language": "en",
                    "verification_status": "verified_checksum",
                    "questions": [{"q_num": 2, "needs_diagram_redraw": True, "snippet": "In the given circuit", "diagram_types": ["circuit"]}],
                },
            ],
            {},
        )
        self.assertEqual(redraw["total_redraw_specs"], 1)
        self.assertEqual(redraw["specs"][0]["source_paper_id"], "en_paper")


if __name__ == "__main__":
    unittest.main()



