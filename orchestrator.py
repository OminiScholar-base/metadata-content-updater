"""流程编排器。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .core.status_manager import StatusManager
from .core.watermark_store import WatermarkStore


@dataclass
class SyncResult:
    """同步结果。"""
    source: str
    status: str  # "success", "partial", "failed"
    articles_processed: int
    articles_success: int
    articles_failed: int
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class Orchestrator:
    """流程编排器。

    编排元数据获取和全文下载的流程：
    1. 获取游标
    2. 调用执行层获取数据
    3. 更新状态表
    4. 更新游标（仅成功时）
    """

    def __init__(
        self,
        state_dir: Path,
        status_manager: StatusManager | None = None,
        watermark_store: WatermarkStore | None = None,
    ) -> None:
        """初始化编排器。

        Args:
            state_dir: 状态存储目录
            status_manager: 状态管理器（可选，默认创建新实例）
            watermark_store: 游标存储（可选，默认创建新实例）
        """
        self._state_dir = Path(state_dir)
        self._status_manager = status_manager or StatusManager(self._state_dir / "status.db")
        self._watermark_store = watermark_store or WatermarkStore(self._state_dir)

    def sync_metadata(
        self,
        source: str,
        fetch_fn: Callable[..., list[dict[str, Any]]],
        **fetch_kwargs: Any,
    ) -> SyncResult:
        """同步元数据。

        Args:
            source: 数据源名称
            fetch_fn: 获取元数据的函数，返回文章列表
            **fetch_kwargs: 传递给 fetch_fn 的参数

        Returns:
            同步结果
        """
        # 1. 获取游标
        last_sync = self._watermark_store.get_watermark(source)

        # 2. 调用执行层
        try:
            artifacts = fetch_fn(**fetch_kwargs)
            status = "success"
            error = None
        except Exception as e:
            artifacts = []
            status = "failed"
            error = str(e)

        # 3. 更新状态表
        success_count = 0
        failed_count = 0

        if status == "success" and artifacts:
            for article in artifacts:
                article_id = article.get("article_id")
                source_id = article.get("source_id")

                if not article_id:
                    failed_count += 1
                    continue

                try:
                    self._status_manager.register_article(
                        article_id=article_id,
                        source=source,
                        source_id=source_id or article_id,
                    )
                    self._status_manager.update_status(
                        article_id=article_id,
                        stage="metadata",
                        status="success",
                        metadata_version=article.get("version"),
                    )
                    success_count += 1
                except Exception:
                    failed_count += 1

        # 4. 更新游标（仅成功时）
        if status == "success" and failed_count == 0:
            self._watermark_store.update_watermark(
                source,
                datetime.now(timezone.utc),
            )

        return SyncResult(
            source=source,
            status=status,
            articles_processed=len(artifacts) if artifacts else 0,
            articles_success=success_count,
            articles_failed=failed_count,
            error=error,
        )

    def sync_content(
        self,
        source: str,
        fetch_fn: Callable[..., dict[str, Any]],
        article_ids: list[str] | None = None,
        **fetch_kwargs: Any,
    ) -> SyncResult:
        """同步全文内容。

        Args:
            source: 数据源名称
            fetch_fn: 获取全文的函数，返回 {"success": bool, "storage_key": str, "error": str}
            article_ids: 指定文章ID列表，None 则查询待处理文章
            **fetch_kwargs: 传递给 fetch_fn 的参数

        Returns:
            同步结果
        """
        # 1. 获取待处理文章
        if article_ids is None:
            pending = self._status_manager.get_pending_articles("content")
            article_ids = [a["article_id"] for a in pending]

        if not article_ids:
            return SyncResult(
                source=source,
                status="success",
                articles_processed=0,
                articles_success=0,
                articles_failed=0,
            )

        # 2. 调用执行层
        success_count = 0
        failed_count = 0

        for article_id in article_ids:
            try:
                # 更新状态为 running
                self._status_manager.update_status(article_id, "content", "running")

                # 调用 fetch_fn
                result = fetch_fn(article_id=article_id, **fetch_kwargs)

                if result and result.get("success"):
                    self._status_manager.update_status(
                        article_id, "content", "success",
                        content_storage_key=result.get("storage_key"),
                        content_format=result.get("format"),
                    )
                    success_count += 1
                else:
                    self._status_manager.update_status(
                        article_id, "content", "failed",
                        error=result.get("error") if result else "Unknown error",
                    )
                    failed_count += 1
            except Exception as e:
                self._status_manager.update_status(
                    article_id, "content", "failed",
                    error=str(e),
                )
                failed_count += 1

        # 3. 返回结果
        if failed_count == 0:
            status = "success"
        elif success_count > 0:
            status = "partial"
        else:
            status = "failed"

        return SyncResult(
            source=source,
            status=status,
            articles_processed=len(article_ids),
            articles_success=success_count,
            articles_failed=failed_count,
        )

    def get_status_stats(self) -> dict[str, int]:
        """获取状态统计。

        Returns:
            包含各阶段待处理和成功数量的字典
        """
        return self._status_manager.get_stats()

    def get_status_manager(self) -> StatusManager:
        """获取状态管理器实例。"""
        return self._status_manager

    def get_watermark_store(self) -> WatermarkStore:
        """获取游标存储实例。"""
        return self._watermark_store
