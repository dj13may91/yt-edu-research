# Class 9 Maths — Question Types & Reference Books Research Report

> **Dataset:** 15 top YouTube channels · 254 videos (`221` long >5m, `7` micro 1–5m, `26` Shorts ≤60s) · 6,386 student comments · 96 full transcripts · 13 YouTube search autocomplete expansions.  
> **Pipeline:** 100% deterministic code-based extraction (`src/question_miner.py` + `config/question_taxonomy.yaml`), with AI used only for this final synthesis.

---

## 1. Executive Summary
Across the top 15 Class 9 Maths channels, **78% of all indexed videos (198 / 254) solve only the NCERT textbook**, overwhelmingly in 1–3 hour one-shots or chapter exercise walkthroughs. Meanwhile, **student demand in comments and YouTube search spikes sharply for reference books and exam-ready question types that almost no major channel covers**:
- **Biggest Book Gaps:** **RS Aggarwal** (`0` videos across 15 channels, Gap Score `34.6`), **RD Sharma** (`0` videos, Gap Score `32.7`), and **NCERT Exemplar** (`1` video, Gap Score `19.5`).
- **Biggest Question-Type Gaps:** **Theorems & Proofs** (`34.9`), **Half-Yearly / Annual / Unit-Test Sample Papers** (`32.3`), **HOTS / Hard / Tricky Questions** (`29.8` — `0` explicit videos), **Case-Study / Competency-Based** (`13.1` — `1` video, `10` search hits), and **Assertion-Reason** (`0` videos).
- **Format Whitespace:** Channels rarely use **Shorts (≤60s)** or **Micro videos (1–5m)** to solve single tricky questions from RD Sharma / Exemplar / Theorems — almost all problem-solving is locked inside multi-hour lectures.

---

## 2. Reference Books: What Platforms Solve vs. What Students Ask For

| Rank | Reference Book | Platform Supply (Videos / Channels) | Student Demand (Comments + Search) | Key Insight |
| :---: | --- | --- | --- | --- |
| 1 | **NCERT Textbook** | **198 videos** across **14 channels** (238M views) | 113 comment requests (3,763 likes), 11 search hits | Baseline table stakes. High confusion around **New vs. Old NCERT** deleted exercises (e.g., Ex 6.3). |
| 2 | **RS Aggarwal** | **0 videos** (0 channels) | 7 requests (63 likes), **12 search hits** | Massive unmet demand (`Gap 34.6`). Students search specific exercises (`Ch 10 Quadrilaterals Ex 10A/10C`, `Lines & Angles`, `Linear Equations`). |
| 3 | **RD Sharma** | **0 videos** (0 channels) | 6 requests (67 likes), **12 search hits** | Massive unmet demand (`Gap 32.7`). High-intent searches (`Ch 10 Ex 10.1–10.3`, `Ch 11 Ex 11.2`, `Lines & Angles`) + direct comments (*"Mam RD Sharma bhi karwa do"*). |
| 4 | **NCERT Exemplar** | **1 video** (Magnet Brains only) | 8 requests (28 likes), **10 search hits** | Huge gap (`Gap 19.5`). Students search specific Exemplar exercises (`Ex 5.3`, `Ex 8.3`, `Ch 1`, `Coordinate Geometry`). |
| 5 | **Sample Papers / Question Banks** | **13 videos** across **4 channels** (16.2M views) | 20 requests (2,295 likes), **10 search hits** | Strongest around **Half-Yearly**, **Annual**, and **KV Teachers Guild** sample papers. Creators frequently monetize via Oswaal/Educart/Amazon links. |
| 6 | **Educart / Arihant / Together With** | **1–9 videos** (mostly mentions/affiliates) | 1–4 comment requests | Mostly asked in *"Which book is best for Class 9 Maths?"* comparisons alongside RD Sharma vs. RS Aggarwal. |

---

## 3. Question Types: Supply vs. Demand Breakdown

### Saturated by Major Channels
- **NCERT Back-Exercises & Solutions:** 97 videos across 12 channels (144.9M views). Dominated by *MD Sir*, *Magnet Brains*, *Mathematics Analysis*, *MKR*, *Pankaj Study Centre*, *Shobhit Nirwan*.
- **Most Important / Repeated Questions:** 27 videos across 9 channels (28.6M views). Popular on *Vedantu*, *Ritik Mishra*, *Next Toppers*.

### High-Value Underserved Question Types
1. **Proofs & Theorems (`Gap 34.9`):** 63 comment requests (7,085 likes) vs. 23 videos. Geometry chapters (*Circles, Triangles, Quadrilaterals, Lines & Angles*) drive the sharpest pain — students understand concepts in one-shots but get stuck writing formal proofs.
2. **School Exam Papers — Half-Yearly / Annual / Unit Tests (`Gap 32.3`):** Unlike Class 10 (where board PYQs dominate), Class 9 students search overwhelmingly for **Half-Yearly 2026**, **Annual Exam 2026**, **1st/2nd Unit Test**, and **KV Sample Papers** (`21` autocomplete hits, `15,617` likes on related comments).
3. **HOTS / Hard / Tricky Questions (`Gap 29.8`):** `0` explicit videos across all 15 channels (only `2` passing transcript mentions). Students explicitly complain that school exam questions feel *"alag hi duniya se"* compared to NCERT exercises.
4. **Case-Study / Competency-Based (`Gap 13.1`):** Only `1` video across 15 channels despite `10` active YouTube search suggestions (e.g., *Ch 2 Polynomials Case Study*).
5. **MCQs / 1-Markers (`Gap 10.1`) & Assertion-Reason (`Gap 5.0`):** Only `9` MCQ videos and `0` Assertion-Reason videos, while unit-test MCQ searches are high.

---

## 4. Channel Strategy Snapshot (15 Channels)
- **NCERT Exercise Specialists:** *MD Sir Class 9*, *Mathematics Analysis*, *Magnet Brains*, *Pankaj Study Centre*, *MKR Class 9th* (high volume of chapter/exercise walkthroughs).
- **One-Shot + Important Questions / PYQ Leaders:** *Shobhit Nirwan - 9th* (101M views), *PW Class 9 - NEEV* (39M views), *Ritik Mishra* (29M views), *Next Toppers* (20M views), *Vedantu CBSE 9th*.
- **Sample Paper Niche:** *Class 9 Learn With Mansi* & *MKR Class 9th* account for 11 of the 13 sample-paper videos.
- **Shorts & Micro Usage:** Only 26 Shorts and 7 micro videos matched Class 9 Maths across all 15 channels — mostly formula sheets/motivation rather than targeted single-question problem solving.

---

## 5. Actionable Content Playbook (Class 9 Maths)
1. **Own the "Beyond NCERT" Series:** Launch chapter-wise **"Top 15 RD Sharma + RS Aggarwal + Exemplar Questions"** per chapter (starting with *Lines & Angles*, *Triangles*, *Quadrilaterals*, *Circles*, *Polynomials*).
2. **School-Exam Calendar Packs:** Publish **Unit Test / Half-Yearly / Annual Exam** paper walkthroughs with explicit **Case-Study + Assertion-Reason + HOTS** sections (huge search volume, near-zero competition).
3. **1-Minute Problem Shorts:** Turn individual **RD Sharma / Exemplar / Theorem proof** questions into 45–60s Shorts + 3-minute micro videos ("1 Tricky Question a Day") — tapping high-engagement Shorts format where competitors aren't solving reference-book problems.
4. **Explicit "New NCERT 2026–27" Tagging:** Call out deleted vs. retained exercises in titles and pinned timestamps to capture recurring syllabus-confusion traffic.
