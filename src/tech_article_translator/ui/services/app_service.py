"""Service facade between UI pages and the Phase 2 backend.

Pages never touch storage or the engine directly — everything goes through
AppService methods submitted onto the AsyncBridge.
"""

import uuid
from pathlib import Path
from dataclasses import dataclass

from tech_article_translator.core.config import EngineConfig
from tech_article_translator.models import ChunkConfig
from tech_article_translator.models import (
    Article,
    NodeTranslationStatus,
    compute_content_hash,
)
from tech_article_translator.models.task import (
    TranslationTaskRecord,
    TranslationTaskStatus,
)
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.article_repo import ArticleRepository
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.history_repo import HistoryRepository
from tech_article_translator.storage.repositories.node_repo import DocumentNodeRepository
from tech_article_translator.storage.repositories.settings_repo import SettingsRepository
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.storage.repositories.terminology_repo import (
    TerminologyRepository,
)
from tech_article_translator.tasks.task_manager import TranslationTaskManager
from tech_article_translator.translation.chunker import Chunker
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import TranslationEngine

MOCK_PROVIDER = "mock"


def _default_url_ledger():
    from tech_article_translator.resources.url_ledger import default_ledger

    return default_ledger()


def make_mock_provider():
    from tech_article_translator.providers.mock_provider import MockProvider

    return MockProvider()


@dataclass
class EditorRow:
    node_id: str
    node_type: str
    chapter_id: str
    chapter_title: str
    original: str
    translated: str
    status: str
    manually_edited: bool
    issues: str = ""


class AppService:
    def __init__(self, db: Database, url_ledger=None):
        self.db = db
        # 已处理 URL 台账(data/url_history.tsv):查重权威来源,可手动编辑
        self.url_ledger = url_ledger or _default_url_ledger()
        # 文章显示标题缓存:任务页 1s 轮询会反复取标题,而 _display_title
        # 要整篇重解析;译文变化时逐 key 失效
        self._title_cache: dict[str, str] = {}
        self.articles = ArticleRepository(db)
        self.nodes = DocumentNodeRepository(db)
        self.chunks = ChunkRepository(db)
        self.tasks = TaskRepository(db)
        self.history = HistoryRepository(db)
        self.settings = SettingsRepository(db)
        self.terminology_repo = TerminologyRepository(db)

    async def ensure_schema(self) -> None:
        await self.db.connect()
        await self.db.migrate()

    async def close(self) -> None:
        await self.db.close()

    async def list_tasks(self, limit: int = 20) -> list[TranslationTaskRecord]:
        return await self.tasks.list_recent(limit=limit)

    async def get_task(self, task_id: str) -> TranslationTaskRecord | None:
        return await self.tasks.get(task_id)

    async def list_articles(self) -> list[Article]:
        rows = await self.db.fetch_all(
            "SELECT id FROM articles ORDER BY updated_at DESC LIMIT 100"
        )
        result = []
        for row in rows:
            article = await self.articles.get(row["id"])
            if article:
                result.append(article)
        return result

    async def list_articles_with_dirs(self) -> list[tuple]:
        """(article, output_dir, display_title) for the articles page."""
        default_dir = await self.settings.get("export_dir", None)
        result = []
        for article in await self.list_articles():
            stored = await self.settings.get(f"export:{article.id}", None)
            title = await self._display_title(article.id)
            result.append((article, stored or default_dir, title))
        return result

    async def delete_article(self, article_id: str) -> None:
        self._title_cache.pop(article_id, None)
        await self.db.execute_many(
            [
                ("DELETE FROM translation_chunks WHERE article_id = ?", (article_id,)),
                ("DELETE FROM document_nodes WHERE article_id = ?", (article_id,)),
                ("DELETE FROM translation_tasks WHERE article_id = ?", (article_id,)),
                ("DELETE FROM app_settings WHERE key = ?", (f"analysis:{article_id}",)),
                ("DELETE FROM app_settings WHERE key = ?", (f"quality:{article_id}",)),
                ("DELETE FROM app_settings WHERE key = ?", (f"export:{article_id}",)),
                ("DELETE FROM translation_history WHERE article_id = ?", (article_id,)),
                ("DELETE FROM articles WHERE id = ?", (article_id,)),
            ]
        )

    async def build_manager(
        self,
        provider,
        provider_name: str,
        model_name: str,
        style: str = "professional",
        target_tokens: int = 3800,
        max_attempts: int = 3,
    ) -> TranslationTaskManager:
        # 术语表必须从持久层加载:空管理器会让 825 条库中术语静默失效
        terminology = await self.terminology_repo.to_manager()
        return TranslationTaskManager(
            provider=provider,
            db=self.db,
            terminology_manager=terminology,
            provider_name=provider_name,
            model_name=model_name,
            chunk_config=ChunkConfig(target_tokens_per_chunk=target_tokens),
            engine_config=EngineConfig(style=style, max_attempts=max_attempts),
        )

    async def check_duplicate(self, source_url: str) -> dict | None:
        """Returns {"article_id"} if this URL was already processed, else None.
        台账文件是权威来源(删行即放行);只有文件尚未建立(升级前的
        旧库)时才用 DB 兜底,避免 DB 记录压过用户的手动删除。"""
        if not source_url:
            return None
        if self.url_ledger.contains(source_url):
            return {"article_id": source_url}
        if self.url_ledger.path.exists():
            return None
        row = await self.db.fetch_one(
            "SELECT a.source_url FROM articles a "
            "JOIN translation_tasks t ON t.article_id = a.id "
            "WHERE a.source_url = ? AND t.status = 'completed' LIMIT 1",
            (source_url,),
        )
        return {"article_id": row["source_url"]} if row else None

    async def _record_url_if_completed(self, manager) -> None:
        """任务完成时把 URL 记入台账(幂等);失败/取消不留痕。"""
        task = getattr(manager, "last_task", None)
        if task is None or task.status.value != "completed":
            return
        article = await self.articles.get(task.article_id)
        if article is None or not article.source_url:
            return
        self.url_ledger.record(article.source_url)

    async def start_translation(
        self,
        text: str,
        title_hint: str,
        source_path: str | None,
        provider,
        provider_name: str,
        model_name: str,
        style: str = "professional",
        target_tokens: int = 3800,
        source_url: str | None = None,
        cancel_event=None,
        progress_callback=None,
    ):
        self.active_cancel_event = cancel_event
        content_hash = compute_content_hash(text)
        article = Article(
            id=f"a-{content_hash[:12]}",
            title=title_hint or "未命名文章",
            source_type="paste" if source_path is None else "markdown",
            source_path=source_path,
            source_url=source_url,
            original_content=text,
            original_content_hash=content_hash,
        )
        doc = MarkdownParser().parse(text)
        self._title_cache.pop(article.id, None)
        manager = await self.build_manager(
            provider, provider_name, model_name, style=style, target_tokens=target_tokens
        )
        result = await manager.start(
            article, doc, analysis=None, cancel_event=cancel_event,
            progress_callback=progress_callback,
        )
        await self._record_url_if_completed(manager)
        return result

    async def resume_translation(
        self,
        article_id: str,
        provider,
        provider_name: str,
        model_name: str,
        style: str | None = None,
        cancel_event=None,
        progress_callback=None,
    ):
        self.active_cancel_event = cancel_event
        self._title_cache.pop(article_id, None)
        latest = await self.tasks.latest_for_article(article_id)
        if latest is not None and latest.task_type == "polishing":
            raise ValueError("这是润色任务,请在任务页用『恢复』(润色)继续")
        # 风格跟随任务持久化值:自然/忠实/自定义任务恢复时不得退回专业风格
        if style is None:
            style = getattr(latest, "style", None) if latest else None
            style = style or "professional"
        manager = await self.build_manager(provider, provider_name, model_name, style=style)
        result = await manager.resume(
            article_id, cancel_event=cancel_event, progress_callback=progress_callback
        )
        await self._record_url_if_completed(manager)
        return result

    async def resume_polishing(
        self,
        article_id: str,
        provider,
        provider_name: str,
        model_name: str,
        level: str | None = None,
        mode: str | None = None,
        cancel_event=None,
        progress_callback=None,
    ):
        from tech_article_translator.core.config import EngineConfig as EC
        from tech_article_translator.models import ChunkConfig as CC
        from tech_article_translator.polishing.polishing_task_manager import (
            PolishingTaskManager,
        )
        from tech_article_translator.translation.terminology_manager import (
            TerminologyManager,
        )

        self._title_cache.pop(article_id, None)
        task = await self.tasks.latest_for_article(article_id)
        if task is not None and task.task_type == "translation":
            raise ValueError("这是翻译任务,请在任务页用『恢复』(翻译)继续")
        resolved_level = level or getattr(task, "polishing_level", None) or "deep"
        # 模式跟随任务持久化值:逐段任务恢复时不得静默切到全文重写
        resolved_mode = mode or getattr(task, "polishing_mode", None) or "fulltext"
        self.active_cancel_event = cancel_event
        manager = PolishingTaskManager(
            provider=provider,
            db=self.db,
            terminology_manager=await self.terminology_repo.to_manager(),
            provider_name=provider_name,
            model_name=model_name,
            chunk_config=CC(),
            polishing_config=EC(),
            level=resolved_level,
            mode=resolved_mode,
        )
        result = await manager.resume_polish(
            article_id, cancel_event=cancel_event, progress_callback=progress_callback
        )
        await self._record_url_if_completed(manager)
        return result

    async def cancel_task(self, task_id: str) -> None:
        task = await self.tasks.get(task_id)
        if task is None:
            return
        task.status = TranslationTaskStatus.CANCELLED
        await self.tasks.update(task)

    async def load_editor_rows(self, article_id: str) -> list[EditorRow]:
        doc = await self.nodes.load_document(article_id)
        if doc is None:
            return []
        chapter_titles = {c.chapter_id: c.title for c in doc.chapters}
        chunk_issues: dict[str, str] = {}
        for chunk in await self.chunks.load_for_article(article_id):
            if chunk.error_message:
                for node_id in chunk.source_node_ids:
                    chunk_issues[node_id] = chunk.error_message
        quality = await self.settings.get(f"quality:{article_id}") or {}
        node_quality: dict[str, list[str]] = {}
        for section in ("structure", "terminology_issues", "semantic"):
            for issue in quality.get(section, []):
                node_quality.setdefault(str(issue.get("node_id", "")), []).append(
                    f"[{section}/{issue.get('severity', '')}] {issue.get('code') or issue.get('type', '')}: "
                    f"{issue.get('message') or issue.get('suggestion', '')}"
                )

        rows = []
        # 只展示顶层节点:重装配按顶层行区间写导出,子节点(list_item 等)
        # 的人工编辑不会体现在输出里,开行编辑等于静默丢失用户修改
        for node in doc.top_level_nodes:
            if not node.is_translatable:
                continue
            quality_hints = node_quality.get(node.node_id, [])
            if quality_hints:
                existing = chunk_issues.get(node.node_id, "")
                merged = (existing + "\n" if existing else "") + "\n".join(quality_hints)
                chunk_issues[node.node_id] = merged
            rows.append(
                EditorRow(
                    node_id=node.node_id,
                    node_type=node.node_type.value,
                    chapter_id=node.chapter_id,
                    chapter_title=chapter_titles.get(node.chapter_id, ""),
                    original=node.raw.rstrip("\n"),
                    translated=(
                        node.translated_content.rstrip("\n")
                        if node.translated_content is not None
                        else ""
                    ),
                    status=node.translation_status.value,
                    manually_edited=node.is_manually_edited,
                    issues=chunk_issues.get(node.node_id, ""),
                )
            )
        return rows

    async def save_manual_edit(self, article_id: str, node_id: str, text: str) -> None:
        self._title_cache.pop(article_id, None)
        doc = await self.nodes.load_document(article_id)
        if doc is None:
            return
        node = doc.node_by_id(node_id)
        old = node.translated_content if node else None
        content = text if text.endswith("\n") else text + "\n"
        if old is not None and old != content:
            await self.history.record(article_id, node_id, old, content, source="manual")
        await self.nodes.update_many_translation(
            article_id,
            [{
                "node_id": node_id,
                "translated_content": content,
                "status": NodeTranslationStatus.COMPLETED,
                "is_manually_edited": True,
            }],
        )

    async def retranslate_node(
        self,
        article_id: str,
        node_id: str,
        provider,
        provider_name: str,
        model_name: str,
        style: str = "professional",
    ):
        self._title_cache.pop(article_id, None)
        doc = await self.nodes.load_document(article_id)
        if doc is None:
            raise ValueError(f"article not found: {article_id}")
        target = next((n for n in doc.top_level_nodes if n.node_id == node_id), None)
        if target is None:
            raise ValueError(f"top-level node not found: {node_id}")
        if target.is_manually_edited:
            raise ValueError("人工修改的段落不会被自动覆盖；如需重译请先在编辑页撤销人工标记")

        prior = {
            n.node_id: n.translated_content
            for n in await self.nodes.load_for_article(article_id)
        }
        chunker = Chunker(ChunkConfig(target_tokens_per_chunk=3800))
        chunks = chunker.build_chunks_for_nodes(doc, article_id, [target])
        engine = TranslationEngine(
            provider=provider,
            terminology=await self.terminology_repo.to_manager(),
            chunk_config=chunker.config,
            engine_config=EngineConfig(style=style),
        )
        result = await engine.translate_existing_chunks(doc, chunks, None)
        if result.aborted_reason is None and result.failed_nodes == 0:
            updates = []
            for node_id_ in chunks[0].source_node_ids:
                node = doc.node_by_id(node_id_)
                if node is None or not node.is_translatable:
                    continue
                for child in doc.nodes:
                    if child.parent_id == node_id_ and child.is_translatable and child.translated_content is not None:
                        old = prior.get(child.node_id)
                        if old is not None and old != child.translated_content:
                            await self.history.record(
                                article_id, child.node_id, old, child.translated_content,
                                source="engine",
                            )
                        updates.append({
                            "node_id": child.node_id,
                            "translated_content": child.translated_content,
                            "status": child.translation_status,
                        })
                if node.translated_content is not None:
                    old = prior.get(node_id_)
                    if old is not None and old != node.translated_content:
                        await self.history.record(
                            article_id, node_id_, old, node.translated_content,
                            source="engine",
                        )
                    updates.append({
                        "node_id": node_id_,
                        "translated_content": node.translated_content,
                        "status": node.translation_status,
                    })
            if updates:
                await self.nodes.update_many_translation(article_id, updates)
        return result

    async def export_article(self, article_id: str, out_dir):
        from pathlib import Path

        from tech_article_translator.export import MarkdownExporter
        from tech_article_translator.resources import ImageManager

        doc = await self.nodes.load_document(article_id)
        if doc is None:
            raise ValueError(f"article not found: {article_id}")
        article = await self.articles.get(article_id)
        outcomes = None
        from tech_article_translator.export.markdown_exporter import translated_title

        title = translated_title(doc) or (article.title if article else None)
        export_result = MarkdownExporter().export(
            doc, Path(out_dir), outcomes=outcomes, filename=title,
        )
        if export_result.md_path is not None and article is not None and article.source_path:
            source_dir = Path(article.source_path).parent
            copy_result = ImageManager().copy_local_images(doc, source_dir, Path(out_dir))
            # 图片引用被改写后,重新生成 markdown 文件
            if copy_result.copied:
                from tech_article_translator.translation.reassembler import reassemble

                export_result.md_path.write_text(reassemble(doc), encoding="utf-8")
        if export_result.md_path is not None:
            await self.settings.set(f"export:{article_id}", str(out_dir))
            mode = await self.settings.get("image_mode", "keep")
            if mode == "download":
                download = await ImageManager().download_remote_images(doc, Path(out_dir))
                if download.copied:
                    from tech_article_translator.translation.reassembler import reassemble

                    export_result.md_path.write_text(reassemble(doc), encoding="utf-8")
        return export_result

    async def fetch_url(self, url: str):
        from tech_article_translator.parsers.webpage_extractor import WebpageExtractor

        return await WebpageExtractor().fetch_article(url)

    async def _display_title(self, article_id: str) -> str:
        """Best title for UI lists: translated h1 > any translated heading > stored title."""
        cached = self._title_cache.get(article_id)
        if cached is not None:
            return cached
        from tech_article_translator.export.markdown_exporter import translated_title

        doc = await self.nodes.load_document(article_id)
        title = ""
        if doc is not None:
            title = translated_title(doc)
            if title.startswith("!"):
                title = ""
        if not title:
            article = await self.articles.get(article_id)
            if article and article.title and not article.title.startswith("!"):
                title = article.title[:60]
        resolved = (title[:60] if title else article_id)
        self._title_cache[article_id] = resolved
        return resolved

    async def list_tasks_with_titles(self, limit: int = 20) -> list:
        """(task, display_title) pairs for the tasks page."""
        tasks = await self.tasks.list_recent(limit=limit)
        result = []
        for task in tasks:
            title = await self._display_title(task.article_id)
            result.append((task, title))
        return result

    async def delete_task(self, task_id: str) -> None:
        """Delete a task and its chunks; article and translations preserved."""
        task = await self.tasks.get(task_id)
        if task is None:
            return
        await self.db.execute_many([
            ("DELETE FROM translation_chunks WHERE article_id = ?", (task.article_id,)),
            ("DELETE FROM translation_tasks WHERE id = ?", (task_id,)),
        ])

    async def delete_completed_tasks(self) -> int:
        """Delete ALL completed task rows (database-wide, not just visible)
        and orphan chunk rows of articles left without any task."""
        rows = await self.db.fetch_all(
            "SELECT id FROM translation_tasks WHERE status = 'completed'"
        )
        if not rows:
            return 0
        ids = tuple(row["id"] for row in rows)
        placeholders = ",".join("?" * len(ids))
        await self.db.execute_many([
            (f"DELETE FROM translation_tasks WHERE id IN ({placeholders})", ids),
            (
                "DELETE FROM translation_chunks WHERE article_id NOT IN"
                " (SELECT DISTINCT article_id FROM translation_tasks)",
                (),
            ),
        ])
        return len(ids)

    async def start_polishing(
        self,
        text: str,
        title_hint: str,
        source_path: str | None,
        provider,
        provider_name: str,
        model_name: str,
        level: str = "standard",
        context_window: int = 1,
        source_url: str | None = None,
        mode: str = "fulltext",
        cancel_event=None,
        progress_callback=None,
    ):
        from tech_article_translator.core.config import EngineConfig as EC
        from tech_article_translator.models import ChunkConfig as CC
        from tech_article_translator.polishing.polishing_task_manager import (
            PolishingTaskManager,
        )

        self.active_cancel_event = cancel_event

        content_hash = compute_content_hash(text)
        article = Article(
            id=f"p-{content_hash[:12]}",
            title=title_hint or "未命名文章",
            source_type="paste" if source_path is None else "markdown",
            source_path=source_path,
            source_url=source_url,
            original_content=text,
            original_content_hash=content_hash,
        )
        doc = self._parse(text)
        self._title_cache.pop(article.id, None)
        manager = PolishingTaskManager(
            provider=provider,
            db=self.db,
            terminology_manager=await self.terminology_repo.to_manager(),
            provider_name=provider_name,
            model_name=model_name,
            chunk_config=CC(),
            polishing_config=EC(),
            level=level,
            context_window=context_window,
            mode=mode,
        )
        result = await manager.start_polish(
            article, doc, cancel_event=cancel_event, progress_callback=progress_callback
        )
        await self._record_url_if_completed(manager)
        return result

    async def provider_hint(self, article_id: str) -> str:
        task = await self.tasks.latest_for_article(article_id)
        return task.provider if task else "mock"

    async def provider_model_hint(self, article_id: str) -> str | None:
        task = await self.tasks.latest_for_article(article_id)
        return task.model if task else None

    async def load_chunk_summaries(self, article_id: str):
        return await self.chunks.load_for_article(article_id)

    async def cancel_active(self) -> None:
        event = getattr(self, "active_cancel_event", None)
        if event is not None:
            event.set()

    async def run_quality_checks(
        self,
        article_id: str,
        with_semantic: bool = False,
        provider=None,
        source_dir=None,
    ) -> dict:
        """Spec 十二: deterministic checks (+ optional AI suggestions).

        Runs inside CHECKING status; results persisted under
        app_settings["quality:{article_id}"].
        """
        from tech_article_translator.models.task import TranslationTaskStatus
        from tech_article_translator.translation.quality_checker import QualityChecker
        from tech_article_translator.translation.semantic_checker import SemanticChecker
        from tech_article_translator.translation.terminology_checker import (
            TerminologyConsistencyChecker,
        )

        task = await self.tasks.latest_for_article(article_id)
        prior_status = None
        if task is not None:
            prior_status = task.status
            task.status = TranslationTaskStatus.CHECKING
            await self.tasks.update(task)

        article = await self.articles.get(article_id)
        if article is None:
            raise ValueError(f"article not found: {article_id}")
        original = self._parse(article.original_content)
        translated = await self.nodes.load_document(article_id)
        manual_edits = {n.node_id for n in translated.nodes if n.is_manually_edited}
        if source_dir is None and article.source_path:
            from pathlib import Path

            source_dir = Path(article.source_path).parent

        quality = QualityChecker().check(
            original, translated, manual_edits=manual_edits, source_dir=source_dir
        )
        terminology = await self.terminology_repo.list_entries(enabled=True)
        terminology_issues = TerminologyConsistencyChecker().check(
            original, translated, terminology
        )
        semantic = []
        if with_semantic and provider is not None:
            semantic = await SemanticChecker(provider=provider).check(
                original, translated, terminology
            )

        report = {
            "passed": quality.passed,
            "structure": [
                {"code": i.code, "severity": i.severity, "node_id": i.node_id, "message": i.message}
                for i in quality.issues
            ],
            "terminology_issues": [
                {"code": i.code, "severity": i.severity, "node_id": i.node_id, "message": i.message}
                for i in terminology_issues
            ],
            "semantic": [
                {
                    "node_id": i.node_id, "type": i.type, "source": i.source,
                    "current": i.current, "suggestion": i.suggestion, "severity": i.severity,
                }
                for i in semantic
            ],
        }
        errors = [i for i in quality.issues if i.severity == "error"]
        high = [i for i in semantic if i.severity == "high"]
        report["quality_summary"] = (
            "fail" if errors else ("warn" if high or semantic or quality.issues else "good")
        )
        await self.settings.set(f"quality:{article_id}", report)

        if task is not None:
            task.status = prior_status or TranslationTaskStatus.COMPLETED
            await self.tasks.update(task)
        return report

    async def get_url_ledger_text(self) -> str:
        if not self.url_ledger.path.exists():
            return (
                "# 已处理文章 URL 记录:删除一行即可允许重新翻译/润色该 URL\n"
                "# URL\t类型(translation/polishing)\t文章标题\t日期\n"
            )
        return self.url_ledger.path.read_text(encoding="utf-8")

    def _parse(self, text: str):
        from tech_article_translator.parsers import MarkdownParser

        return MarkdownParser().parse(text)

    async def get_setting(self, key, default=None):
        return await self.settings.get(key, default)

    async def set_setting(self, key, value):
        await self.settings.set(key, value)

    async def store_api_key(self, provider: str, key: str) -> bool:
        from tech_article_translator.core import secrets

        return secrets.store_api_key(provider, key)

    async def test_provider_connection(self, name: str, base_url: str, model: str) -> str:
        from tech_article_translator.core import secrets
        from tech_article_translator.core.config import ProviderConfig
        from tech_article_translator.providers.openai_provider import OpenAIProvider

        api_key = secrets.get_api_key(name)
        if not api_key:
            return "未配置 API Key,无法测试"
        provider = OpenAIProvider(
            ProviderConfig(
                name=name,
                api_base=base_url or None,
                api_key=api_key,
                model=model or name,
                timeout=30.0,
                max_output_tokens=64,
            )
        )
        reply = await provider.complete(
            "You are a connection test. Reply with the single word: pong.",
            "ping",
            json_mode=False,
        )
        return f"连接成功:{reply[:40]}"

    async def list_terminology(self):
        return await self.terminology_repo.list_entries()

    async def upsert_terminology(self, entries) -> None:
        await self.terminology_repo.upsert(entries)

    async def delete_terminology(self, entry_id: str) -> None:
        await self.terminology_repo.delete(entry_id)

    async def import_terminology_csv(self, path) -> int:
        manager = TerminologyManager()
        count = manager.import_csv(Path(path))
        await self.terminology_repo.upsert(manager.list_entries())
        return count

    async def export_terminology_csv(self, path) -> int:
        manager = await self.terminology_repo.to_manager()
        return manager.export_csv(Path(path))

    async def detect_conflicts(self):
        manager = await self.terminology_repo.to_manager()
        return [
            (f"{a.source_term}/{a.target_term}", f"{b.source_term}/{b.target_term}")
            for a, b in manager.detect_conflicts()
        ]

