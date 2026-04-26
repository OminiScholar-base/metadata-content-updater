"""状态表管理。"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class StatusManager:
    """文章处理状态管理器。

    使用 SQLite 存储文章处理状态，支持事务。
    """

    def __init__(self, db_path: Path) -> None:
        """初始化状态管理器。

        Args:
            db_path: 数据库文件路径
        """
        self._db_path = Path(db_path)
        self._init_db()

    def _init_db(self) -> None:
        """初始化数据库表。"""
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(self._db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS article_update_status (
                    article_id TEXT PRIMARY KEY,
                    metadata_status TEXT DEFAULT 'pending',
                    metadata_time TEXT,
                    metadata_error TEXT,
                    metadata_version TEXT,
                    content_status TEXT DEFAULT 'pending',
                    content_time TEXT,
                    content_error TEXT,
                    content_format TEXT,
                    content_storage_key TEXT,
                    parse_status TEXT DEFAULT 'pending',
                    parse_time TEXT,
                    parse_error TEXT,
                    source TEXT,
                    source_id TEXT,
                    retry_count INTEGER DEFAULT 0,
                    max_retry INTEGER DEFAULT 3,
                    last_retry_time TEXT,
                    next_retry_time TEXT,
                    created_at TEXT,
                    updated_at TEXT
                )
            """)
            # 创建索引
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_metadata_status "
                "ON article_update_status(metadata_status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_content_status "
                "ON article_update_status(content_status)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_source "
                "ON article_update_status(source)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_next_retry "
                "ON article_update_status(next_retry_time)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_source_id "
                "ON article_update_status(source, source_id)"
            )

    def register_article(self, article_id: str, source: str, source_id: str) -> None:
        """注册新文章。

        Args:
            article_id: 文章唯一标识符
            source: 数据源 (pmc | arxiv | biorxiv | medrxiv)
            source_id: 原始ID (PMID/PMCID/arXiv ID)
        """
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO article_update_status
                (article_id, source, source_id, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (article_id, source, source_id, now, now),
            )

    def update_status(
        self,
        article_id: str,
        stage: str,
        status: str,
        error: str | None = None,
        **extra: Any,
    ) -> None:
        """更新文章处理状态。

        Args:
            article_id: 文章唯一标识符
            stage: 处理阶段 (metadata | content | parse)
            status: 状态值 (pending | running | success | failed_xxx)
            error: 错误信息（可选）
            **extra: 额外字段（如 metadata_version, content_format 等）
        """
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self._db_path) as conn:
            if stage == "metadata":
                version = extra.get("metadata_version")
                conn.execute(
                    """
                    UPDATE article_update_status
                    SET metadata_status=?, metadata_time=?, metadata_error=?,
                        metadata_version=?, updated_at=?
                    WHERE article_id=?
                    """,
                    (status, now, error, version, now, article_id),
                )
            elif stage == "content":
                content_format = extra.get("content_format")
                storage_key = extra.get("content_storage_key")
                conn.execute(
                    """
                    UPDATE article_update_status
                    SET content_status=?, content_time=?, content_error=?,
                        content_format=?, content_storage_key=?, updated_at=?
                    WHERE article_id=?
                    """,
                    (status, now, error, content_format, storage_key, now, article_id),
                )
            elif stage == "parse":
                conn.execute(
                    """
                    UPDATE article_update_status
                    SET parse_status=?, parse_time=?, parse_error=?, updated_at=?
                    WHERE article_id=?
                    """,
                    (status, now, error, now, article_id),
                )

    def get_pending_articles(self, stage: str, limit: int = 100) -> list[dict]:
        """获取待处理的文章列表。

        Args:
            stage: 处理阶段 (metadata | content | parse)
            limit: 返回数量限制

        Returns:
            待处理文章列表，每个元素为字段字典
        """
        status_field = f"{stage}_status"
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                f"""
                SELECT * FROM article_update_status
                WHERE {status_field} = 'pending'
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(row) for row in rows]

    def get_stats(self) -> dict:
        """获取状态统计。

        Returns:
            包含各阶段待处理和成功数量的字典
        """
        with sqlite3.connect(self._db_path) as conn:
            metadata_pending = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE metadata_status='pending'"
            ).fetchone()[0]
            metadata_success = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE metadata_status='success'"
            ).fetchone()[0]
            content_pending = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE content_status='pending'"
            ).fetchone()[0]
            content_success = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE content_status='success'"
            ).fetchone()[0]
            parse_pending = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE parse_status='pending'"
            ).fetchone()[0]
            parse_success = conn.execute(
                "SELECT COUNT(*) FROM article_update_status WHERE parse_status='success'"
            ).fetchone()[0]
            return {
                "metadata_pending": metadata_pending,
                "metadata_success": metadata_success,
                "content_pending": content_pending,
                "content_success": content_success,
                "parse_pending": parse_pending,
                "parse_success": parse_success,
            }

    def get_article(self, article_id: str) -> dict | None:
        """获取单个文章的状态信息。

        Args:
            article_id: 文章唯一标识符

        Returns:
            文章状态字典，不存在则返回 None
        """
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute(
                "SELECT * FROM article_update_status WHERE article_id=?",
                (article_id,),
            ).fetchone()
            return dict(row) if row else None

    def increment_retry(self, article_id: str) -> bool:
        """增加重试计数。

        Args:
            article_id: 文章唯一标识符

        Returns:
            是否还可以继续重试
        """
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self._db_path) as conn:
            # 先获取当前计数和最大值
            row = conn.execute(
                "SELECT retry_count, max_retry FROM article_update_status WHERE article_id=?",
                (article_id,),
            ).fetchone()
            if row is None:
                return False

            retry_count, max_retry = row
            new_count = retry_count + 1

            if new_count > max_retry:
                return False

            conn.execute(
                """
                UPDATE article_update_status
                SET retry_count=?, last_retry_time=?, updated_at=?
                WHERE article_id=?
                """,
                (new_count, now, now, article_id),
            )
            return True

    def set_next_retry_time(self, article_id: str, next_retry_time: datetime) -> None:
        """设置下次重试时间。

        Args:
            article_id: 文章唯一标识符
            next_retry_time: 下次重试时间
        """
        now = datetime.now(timezone.utc).isoformat()
        retry_str = next_retry_time.isoformat()
        with sqlite3.connect(self._db_path) as conn:
            conn.execute(
                """
                UPDATE article_update_status
                SET next_retry_time=?, updated_at=?
                WHERE article_id=?
                """,
                (retry_str, now, article_id),
            )

    def get_retryable_articles(self, limit: int = 100) -> list[dict]:
        """获取可以重试的文章列表。

        Args:
            limit: 返回数量限制

        Returns:
            可重试文章列表
        """
        now = datetime.now(timezone.utc).isoformat()
        with sqlite3.connect(self._db_path) as conn:
            conn.row_factory = sqlite3.Row
            rows = conn.execute(
                """
                SELECT * FROM article_update_status
                WHERE next_retry_time IS NOT NULL
                  AND next_retry_time <= ?
                  AND retry_count < max_retry
                LIMIT ?
                """,
                (now, limit),
            ).fetchall()
            return [dict(row) for row in rows]

    def mark_all_pending_for_stage(self, stage: str, article_ids: list[str]) -> int:
        """批量注册文章为待处理状态。

        Args:
            stage: 处理阶段
            article_ids: 文章ID列表

        Returns:
            新注册的文章数量
        """
        now = datetime.now(timezone.utc).isoformat()
        count = 0
        with sqlite3.connect(self._db_path) as conn:
            for article_id in article_ids:
                cursor = conn.execute(
                    """
                    INSERT OR IGNORE INTO article_update_status
                    (article_id, created_at, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (article_id, now, now),
                )
                if cursor.rowcount > 0:
                    count += 1
        return count
