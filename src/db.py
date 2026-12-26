"""SQLite storage layer configured for single-file Git-friendly persistence."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS tracks (
    track_id TEXT PRIMARY KEY,
    config_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channels (
    channel_id TEXT PRIMARY KEY,
    handle TEXT,
    title TEXT,
    description TEXT,
    country TEXT,
    subscriber_count INTEGER,
    view_count INTEGER,
    video_count INTEGER,
    uploads_playlist_id TEXT,
    fetched_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS track_channels (
    track_id TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    role TEXT NOT NULL,
    rank INTEGER NOT NULL,
    relevance_score REAL NOT NULL,
    matched_queries TEXT,
    discovered_at TEXT NOT NULL,
    PRIMARY KEY (track_id, channel_id),
    FOREIGN KEY (track_id) REFERENCES tracks(track_id),
    FOREIGN KEY (channel_id) REFERENCES channels(channel_id)
);

CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    channel_id TEXT NOT NULL,
    track_id TEXT NOT NULL,
    title TEXT,
    description TEXT,
    published_at TEXT,
    duration_sec INTEGER,
    view_count INTEGER,
    like_count INTEGER,
    comment_count INTEGER,
    tags_json TEXT,
    default_audio_lang TEXT,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (channel_id) REFERENCES channels(channel_id),
    FOREIGN KEY (track_id) REFERENCES tracks(track_id)
);

CREATE TABLE IF NOT EXISTS comments (
    comment_id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    author TEXT,
    text TEXT,
    like_count INTEGER,
    reply_count INTEGER,
    published_at TEXT,
    category TEXT NOT NULL,
    matched_signals TEXT,
    signal_score REAL NOT NULL,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (video_id) REFERENCES videos(video_id)
);

CREATE TABLE IF NOT EXISTS transcripts (
    video_id TEXT PRIMARY KEY,
    language TEXT,
    is_generated INTEGER,
    source TEXT,
    status TEXT NOT NULL,
    char_count INTEGER DEFAULT 0,
    word_count INTEGER DEFAULT 0,
    est_tokens INTEGER DEFAULT 0,
    full_text TEXT,
    error TEXT,
    fetched_at TEXT NOT NULL,
    FOREIGN KEY (video_id) REFERENCES videos(video_id)
);

CREATE TABLE IF NOT EXISTS transcript_chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL,
    chapter_index INTEGER NOT NULL,
    title TEXT,
    start_sec INTEGER NOT NULL,
    end_sec INTEGER NOT NULL,
    word_count INTEGER NOT NULL,
    est_tokens INTEGER NOT NULL,
    text TEXT,
    UNIQUE (video_id, chapter_index),
    FOREIGN KEY (video_id) REFERENCES videos(video_id)
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_id TEXT NOT NULL,
    stages TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    quota_units INTEGER DEFAULT 0,
    summary_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_videos_track ON videos(track_id, channel_id);
CREATE INDEX IF NOT EXISTS idx_comments_video ON comments(video_id, category);
CREATE INDEX IF NOT EXISTS idx_chapters_video ON transcript_chapters(video_id, chapter_index);
"""


SCHEMA_VERSION = 2


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


def _migration_v1_video_chapters(conn: sqlite3.Connection) -> None:
    """Create edition-aware many-to-many video_chapters sidecar table."""
    if not _table_exists(conn, "video_chapters"):
        conn.execute(
            """
            CREATE TABLE video_chapters (
                video_id TEXT NOT NULL,
                chapter_slug TEXT NOT NULL,
                syllabus_edition TEXT NOT NULL DEFAULT 'unknown',
                match_source TEXT NOT NULL,
                confidence REAL NOT NULL,
                PRIMARY KEY (video_id, chapter_slug, syllabus_edition),
                FOREIGN KEY (video_id) REFERENCES videos(video_id)
            )
            """
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_video_chapters_slug ON video_chapters(chapter_slug, syllabus_edition)"
    )


def _migration_v2_question_signals(conn: sqlite3.Connection) -> None:
    """Create generic book & question-type signal tables for videos and comments."""
    if not _table_exists(conn, "video_question_signals"):
        conn.execute(
            """
            CREATE TABLE video_question_signals (
                video_id TEXT NOT NULL,
                signal_kind TEXT NOT NULL,
                signal_slug TEXT NOT NULL,
                match_source TEXT NOT NULL,
                hit_count INTEGER NOT NULL DEFAULT 1,
                format_bucket TEXT NOT NULL DEFAULT 'long',
                PRIMARY KEY (video_id, signal_kind, signal_slug, match_source),
                FOREIGN KEY (video_id) REFERENCES videos(video_id)
            )
            """
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_vqs_kind_slug ON video_question_signals(signal_kind, signal_slug)"
    )

    if not _table_exists(conn, "comment_question_signals"):
        conn.execute(
            """
            CREATE TABLE comment_question_signals (
                comment_id TEXT NOT NULL,
                video_id TEXT NOT NULL,
                signal_kind TEXT NOT NULL,
                signal_slug TEXT NOT NULL,
                is_request INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (comment_id, signal_kind, signal_slug),
                FOREIGN KEY (comment_id) REFERENCES comments(comment_id),
                FOREIGN KEY (video_id) REFERENCES videos(video_id)
            )
            """
        )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_cqs_kind_slug ON comment_question_signals(signal_kind, signal_slug, is_request)"
    )


MIGRATIONS = [
    (1, _migration_v1_video_chapters),
    (2, _migration_v2_question_signals),
]


def run_migrations(conn: sqlite3.Connection) -> int:
    """Run pending schema migrations guarded by PRAGMA user_version."""
    current = int(conn.execute("PRAGMA user_version;").fetchone()[0])
    for version, fn in MIGRATIONS:
        if version > current:
            fn(conn)
            conn.execute(f"PRAGMA user_version = {int(version)};")
            current = version
    conn.commit()
    return current


class ResearchDB:
    """SQLite database helper using journal_mode=DELETE for clean single-file Git sync."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=DELETE;")
        self.conn.execute("PRAGMA foreign_keys=ON;")
        self.conn.executescript(SCHEMA_SQL)
        run_migrations(self.conn)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "ResearchDB":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def upsert_track(self, track_id: str, config: Dict[str, Any]) -> None:
        config_json = json.dumps(config, ensure_ascii=False, sort_keys=True)
        existing = self.conn.execute(
            "SELECT config_json FROM tracks WHERE track_id = ?",
            (track_id,),
        ).fetchone()
        if existing is not None and existing["config_json"] == config_json:
            return
        self.conn.execute(
            """
            INSERT INTO tracks (track_id, config_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(track_id) DO UPDATE SET
                config_json = excluded.config_json,
                updated_at = excluded.updated_at
            """,
            (track_id, config_json, utc_now()),
        )
        self.conn.commit()

    def upsert_channel(self, channel: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO channels (
                channel_id, handle, title, description, country,
                subscriber_count, view_count, video_count, uploads_playlist_id, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(channel_id) DO UPDATE SET
                handle = excluded.handle,
                title = excluded.title,
                description = excluded.description,
                country = excluded.country,
                subscriber_count = excluded.subscriber_count,
                view_count = excluded.view_count,
                video_count = excluded.video_count,
                uploads_playlist_id = excluded.uploads_playlist_id,
                fetched_at = excluded.fetched_at
            """,
            (
                channel["channel_id"],
                channel.get("handle", ""),
                channel.get("title", ""),
                channel.get("description", ""),
                channel.get("country", ""),
                int(channel.get("subscriber_count", 0)),
                int(channel.get("view_count", 0)),
                int(channel.get("video_count", 0)),
                channel.get("uploads_playlist_id", ""),
                utc_now(),
            ),
        )

    def replace_track_channels(self, track_id: str, entries: Iterable[Dict[str, Any]]) -> None:
        now = utc_now()
        self.conn.execute("DELETE FROM track_channels WHERE track_id = ?", (track_id,))
        self.conn.executemany(
            """
            INSERT INTO track_channels (
                track_id, channel_id, role, rank, relevance_score, matched_queries, discovered_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    track_id,
                    e["channel_id"],
                    e["role"],
                    int(e["rank"]),
                    float(e["relevance_score"]),
                    json.dumps(e.get("matched_queries", []), ensure_ascii=False),
                    now,
                )
                for e in entries
            ],
        )
        self.conn.commit()

    def get_track_channels(self, track_id: str, role: Optional[str] = None) -> List[sqlite3.Row]:
        if role:
            cur = self.conn.execute(
                """
                SELECT tc.*, c.handle, c.title, c.description, c.country,
                       c.subscriber_count, c.view_count, c.video_count, c.uploads_playlist_id
                FROM track_channels tc
                JOIN channels c ON c.channel_id = tc.channel_id
                WHERE tc.track_id = ? AND tc.role = ?
                ORDER BY tc.rank ASC
                """,
                (track_id, role),
            )
        else:
            cur = self.conn.execute(
                """
                SELECT tc.*, c.handle, c.title, c.description, c.country,
                       c.subscriber_count, c.view_count, c.video_count, c.uploads_playlist_id
                FROM track_channels tc
                JOIN channels c ON c.channel_id = tc.channel_id
                WHERE tc.track_id = ?
                ORDER BY tc.rank ASC
                """,
                (track_id,),
            )
        return cur.fetchall()

    def upsert_video(self, video: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO videos (
                video_id, channel_id, track_id, title, description, published_at,
                duration_sec, view_count, like_count, comment_count, tags_json,
                default_audio_lang, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                channel_id = excluded.channel_id,
                track_id = excluded.track_id,
                title = excluded.title,
                description = excluded.description,
                published_at = excluded.published_at,
                duration_sec = excluded.duration_sec,
                view_count = excluded.view_count,
                like_count = excluded.like_count,
                comment_count = excluded.comment_count,
                tags_json = excluded.tags_json,
                default_audio_lang = excluded.default_audio_lang,
                fetched_at = excluded.fetched_at
            """,
            (
                video["video_id"],
                video["channel_id"],
                video["track_id"],
                video.get("title", ""),
                video.get("description", ""),
                video.get("published_at", ""),
                int(video.get("duration_sec", 0)),
                int(video.get("view_count", 0)),
                int(video.get("like_count", 0)),
                int(video.get("comment_count", 0)),
                json.dumps(video.get("tags", []), ensure_ascii=False),
                video.get("default_audio_lang", ""),
                utc_now(),
            ),
        )

    def get_track_videos(self, track_id: str) -> List[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT v.*, c.title AS channel_title, c.handle AS channel_handle
            FROM videos v
            JOIN channels c ON c.channel_id = v.channel_id
            WHERE v.track_id = ?
            ORDER BY v.view_count DESC
            """,
            (track_id,),
        ).fetchall()

    def get_video_ids_with_comments(self, track_id: str) -> Set[str]:
        rows = self.conn.execute(
            """
            SELECT DISTINCT c.video_id
            FROM comments c
            JOIN videos v ON v.video_id = c.video_id
            WHERE v.track_id = ?
            """,
            (track_id,),
        ).fetchall()
        return {r["video_id"] for r in rows}

    def replace_video_comments(self, video_id: str, comments: List[Dict[str, Any]]) -> None:
        now = utc_now()
        self.conn.execute("DELETE FROM comments WHERE video_id = ?", (video_id,))
        if comments:
            self.conn.executemany(
                """
                INSERT INTO comments (
                    comment_id, video_id, author, text, like_count, reply_count,
                    published_at, category, matched_signals, signal_score, fetched_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        c["comment_id"],
                        video_id,
                        c.get("author", ""),
                        c.get("text", ""),
                        int(c.get("like_count", 0)),
                        int(c.get("reply_count", 0)),
                        c.get("published_at", ""),
                        c["category"],
                        c.get("matched_signals", ""),
                        float(c.get("signal_score", 0.0)),
                        now,
                    )
                    for c in comments
                ],
            )
        self.conn.commit()

    def get_video_ids_by_transcript_status(self, track_id: str, statuses: Iterable[str]) -> Set[str]:
        status_list = [s for s in statuses if s]
        if not status_list:
            return set()
        placeholders = ",".join("?" for _ in status_list)
        rows = self.conn.execute(
            f"""
            SELECT t.video_id
            FROM transcripts t
            JOIN videos v ON v.video_id = t.video_id
            WHERE v.track_id = ? AND t.status IN ({placeholders})
            """,
            (track_id, *status_list),
        ).fetchall()
        return {r["video_id"] for r in rows}

    def get_video_ids_with_transcripts(self, track_id: str, include_failed: bool = False) -> Set[str]:
        if include_failed:
            rows = self.conn.execute(
                """
                SELECT t.video_id
                FROM transcripts t
                JOIN videos v ON v.video_id = t.video_id
                WHERE v.track_id = ?
                """,
                (track_id,),
            ).fetchall()
            return {r["video_id"] for r in rows}
        return self.get_video_ids_by_transcript_status(track_id, ("ok", "no_captions"))

    def upsert_transcript(
        self,
        video_id: str,
        *,
        language: str = "",
        is_generated: Optional[bool] = None,
        source: str = "",
        status: str,
        full_text: str = "",
        error: str = "",
        chapters: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        words = full_text.split()
        word_count = len(words)
        char_count = len(full_text)
        est_tokens = int(round(word_count * 1.3))
        is_gen_int = None if is_generated is None else int(bool(is_generated))
        # Avoid duplicating multi-hour transcript text in both transcripts and transcript_chapters.
        stored_full_text = "" if chapters else full_text

        self.conn.execute(
            """
            INSERT INTO transcripts (
                video_id, language, is_generated, source, status,
                char_count, word_count, est_tokens, full_text, error, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(video_id) DO UPDATE SET
                language = excluded.language,
                is_generated = excluded.is_generated,
                source = excluded.source,
                status = excluded.status,
                char_count = excluded.char_count,
                word_count = excluded.word_count,
                est_tokens = excluded.est_tokens,
                full_text = excluded.full_text,
                error = excluded.error,
                fetched_at = excluded.fetched_at
            """,
            (
                video_id,
                language,
                is_gen_int,
                source,
                status,
                char_count,
                word_count,
                est_tokens,
                stored_full_text,
                error,
                utc_now(),
            ),
        )
        self.conn.execute("DELETE FROM transcript_chapters WHERE video_id = ?", (video_id,))
        if chapters:
            self.conn.executemany(
                """
                INSERT INTO transcript_chapters (
                    video_id, chapter_index, title, start_sec, end_sec, word_count, est_tokens, text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        video_id,
                        int(ch["chapter_index"]),
                        ch.get("title", ""),
                        int(ch["start_sec"]),
                        int(ch["end_sec"]),
                        int(ch["word_count"]),
                        int(ch["est_tokens"]),
                        ch.get("text", ""),
                    )
                    for ch in chapters
                ],
            )
        self.conn.commit()

    def promote_seed_channels(self, track_id: str, seed_handles_or_ids: List[str]) -> int:
        """Promote any matching channels already in DB for track_id to role='top'."""
        if not seed_handles_or_ids:
            return 0
        normalized = set()
        for s in seed_handles_or_ids:
            clean = s.strip().lower()
            if not clean:
                continue
            normalized.add(clean)
            if not clean.startswith("@") and not clean.startswith("uc"):
                normalized.add("@" + clean)

        rows = self.conn.execute(
            """
            SELECT tc.channel_id, tc.role, c.handle, c.title
            FROM track_channels tc
            JOIN channels c ON c.channel_id = tc.channel_id
            WHERE tc.track_id = ?
            """,
            (track_id,),
        ).fetchall()

        promoted = 0
        for r in rows:
            cid_l = str(r["channel_id"] or "").lower()
            handle_l = str(r["handle"] or "").lower()
            title_l = str(r["title"] or "").lower()
            if cid_l in normalized or handle_l in normalized or title_l in normalized:
                if r["role"] != "top":
                    self.conn.execute(
                        "UPDATE track_channels SET role = 'top' WHERE track_id = ? AND channel_id = ?",
                        (track_id, r["channel_id"]),
                    )
                    promoted += 1
        if promoted:
            self.conn.commit()
        return promoted

    def promote_top_channels(self, track_id: str, target_count: int) -> int:
        """Promote highest-ranked similar channels to role='top' until target_count is reached."""
        target_count = int(target_count or 0)
        if target_count <= 0:
            return 0
        current_top = int(
            self.conn.execute(
                "SELECT COUNT(*) FROM track_channels WHERE track_id = ? AND role = 'top'",
                (track_id,),
            ).fetchone()[0]
        )
        needed = target_count - current_top
        if needed <= 0:
            return 0
        rows = self.conn.execute(
            """
            SELECT channel_id
            FROM track_channels
            WHERE track_id = ? AND role = 'similar'
            ORDER BY rank ASC
            LIMIT ?
            """,
            (track_id, needed),
        ).fetchall()
        for r in rows:
            self.conn.execute(
                "UPDATE track_channels SET role = 'top' WHERE track_id = ? AND channel_id = ?",
                (track_id, r["channel_id"]),
            )
        if rows:
            self.conn.commit()
        return len(rows)

    def replace_track_question_signals(
        self,
        track_id: str,
        video_signals: Iterable[Dict[str, Any]],
        comment_signals: Iterable[Dict[str, Any]],
    ) -> None:
        """Atomically replace stored book & question-type signals for all videos/comments in a track."""
        self.conn.execute(
            """
            DELETE FROM video_question_signals
            WHERE video_id IN (SELECT video_id FROM videos WHERE track_id = ?)
            """,
            (track_id,),
        )
        self.conn.execute(
            """
            DELETE FROM comment_question_signals
            WHERE video_id IN (SELECT video_id FROM videos WHERE track_id = ?)
            """,
            (track_id,),
        )
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO video_question_signals (
                video_id, signal_kind, signal_slug, match_source, hit_count, format_bucket
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    s["video_id"],
                    s["signal_kind"],
                    s["signal_slug"],
                    s["match_source"],
                    int(s.get("hit_count", 1)),
                    s.get("format_bucket", "long"),
                )
                for s in video_signals
            ],
        )
        self.conn.executemany(
            """
            INSERT OR REPLACE INTO comment_question_signals (
                comment_id, video_id, signal_kind, signal_slug, is_request
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    s["comment_id"],
                    s["video_id"],
                    s["signal_kind"],
                    s["signal_slug"],
                    1 if s.get("is_request") else 0,
                )
                for s in comment_signals
            ],
        )
        self.conn.commit()

    def compact(self) -> None:
        """Clear duplicate full_text where chapters exist and VACUUM."""
        self.conn.execute(
            """
            UPDATE transcripts
            SET full_text = ''
            WHERE full_text != ''
              AND video_id IN (SELECT DISTINCT video_id FROM transcript_chapters)
            """
        )
        self.conn.commit()
        self.conn.execute("VACUUM;")

    def start_run(self, track_id: str, stages: List[str]) -> int:
        cur = self.conn.execute(
            """
            INSERT INTO pipeline_runs (track_id, stages, started_at)
            VALUES (?, ?, ?)
            """,
            (track_id, ",".join(stages), utc_now()),
        )
        self.conn.commit()
        return int(cur.lastrowid)

    def finish_run(self, run_id: int, quota_units: int, summary: Dict[str, Any]) -> None:
        self.conn.execute(
            """
            UPDATE pipeline_runs
            SET finished_at = ?, quota_units = ?, summary_json = ?
            WHERE run_id = ?
            """,
            (utc_now(), int(quota_units), json.dumps(summary, ensure_ascii=False), run_id),
        )
        self.conn.commit()
