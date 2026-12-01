"""Command-line entry point.

translate: file -> parse -> analyze -> chunk -> translate -> export
           (persistent by default; --no-db for the direct Phase 1 path)
resume  : continue a persisted task from its checkpoint
tasks   : list/show persisted tasks
config  : keychain API keys and settings
inspect : print the parsed node tree for debugging
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from tech_article_translator.core import secrets
from tech_article_translator.core.config import (
    AppSettings,
    EngineConfig,
    ProviderConfig,
)
from tech_article_translator.core.exceptions import TranslationAppError
from tech_article_translator.core.logger import setup_logging
from tech_article_translator.export import MarkdownExporter
from tech_article_translator.models import (
    Article,
    ChunkConfig,
    ChunkStatus,
    compute_content_hash,
)
from tech_article_translator.models.task import TranslationTaskStatus
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.resources import ImageManager
from tech_article_translator.storage.database import Database
from tech_article_translator.storage.repositories.chunk_repo import ChunkRepository
from tech_article_translator.storage.repositories.terminology_repo import (
    TerminologyRepository,
)
from tech_article_translator.storage.repositories.task_repo import TaskRepository
from tech_article_translator.tasks.checkpoint_manager import CheckpointManager
from tech_article_translator.tasks.task_manager import TranslationTaskManager
from tech_article_translator.translation.analyzer import ArticleAnalyzer
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import TranslationEngine

logger = logging.getLogger("tech_article_translator.cli")

STYLES = ("auto", "professional", "natural", "faithful", "popular", "custom")

_DEEPSEEK_BASE = "https://api.deepseek.com"
_SETTINGS_WHITELIST = {"default_provider", "style", "target_tokens", "export_dir", "max_concurrency"}


def _load_dotenv() -> None:
    """Minimal .env loader (KEY=VALUE lines); real env vars take precedence."""
    env_path = Path(".env")
    if not env_path.exists():
        return
    import os

    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip("'\"")
        if key and key not in os.environ:
            os.environ[key] = value


def _build_provider(args) -> BaseLLMProvider:
    if args.mock or args.provider == "mock":
        print("使用 Mock Provider（输出带【MOCK】标记，仅供流水线验证）")
        return MockProvider()
    from tech_article_translator.providers.factory import build_provider
    if args.provider in {"deepseek", "glm", "openai"}:
        return build_provider(args.provider)
    from tech_article_translator.providers.openai_provider import OpenAIProvider

    if args.provider == "deepseek":
        api_key = secrets.get_api_key("deepseek")
        if not api_key:
            raise SystemExit(
                "未配置 DeepSeek API Key：请运行 config set-key deepseek，"
                "或设置环境变量 TAT_DEEPSEEK_API_KEY"
            )
        import os

        config = ProviderConfig(
            name="deepseek",
            api_base=_DEEPSEEK_BASE,
            api_key=api_key,
            model=os.environ.get("TAT_DEEPSEEK_MODEL", "deepseek-chat"),
        )
        return OpenAIProvider(config)
    if args.provider == "openai":
        config = ProviderConfig.from_env("openai")
        if not config.api_key:
            config = config.model_copy(
                update={"api_key": secrets.get_api_key("openai")}
            )
        if not config.api_key:
            raise SystemExit(
                "未配置 API Key：请运行 config set-key openai，"
                "或设置环境变量 TAT_OPENAI_API_KEY（或写入 .env）"
            )
        return OpenAIProvider(config)
    raise SystemExit(f"不支持的 provider：{args.provider}（当前支持 openai / deepseek / mock）")


def _read_input(path: str) -> str:
    file_path = Path(path)
    if not file_path.exists():
        raise SystemExit(f"输入文件不存在：{file_path}")
    try:
        text = file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise SystemExit(f"文件不是有效的 UTF-8 编码：{file_path}（{error}）") from error
    if file_path.suffix.lower() in {".html", ".htm"}:
        from tech_article_translator.parsers.html_parser import html_to_markdown
        from tech_article_translator.core.exceptions import TranslationAppError

        try:
            return html_to_markdown(text)
        except TranslationAppError as error:
            raise SystemExit(f"HTML 导入失败：{error}") from error
    return text


def _engine_configs(args):
    custom_prompt = None
    style = args.style
    if getattr(args, "custom_prompt", None):
        custom_prompt = Path(args.custom_prompt).read_text(encoding="utf-8")
        style = "custom"
    chunk_config = ChunkConfig(
        max_input_tokens=args.max_input_tokens,
        target_tokens_per_chunk=args.target_tokens,
    )
    engine_config = EngineConfig(style=style, custom_prompt=custom_prompt)
    return chunk_config, engine_config


async def _run_pipeline(analyzer, engine, doc):
    """Analysis and translation share one event loop: the provider's HTTP
    connection pool is bound to the loop that first used it."""
    analysis = None
    try:
        analysis = await analyzer.analyze(doc)
        print(f"全文分析完成：《{analysis.article_title}》（{analysis.domain}）")
    except TranslationAppError as error:
        print(f"全文分析失败（{error}），将使用无摘要模式继续翻译")
    result = await engine.translate_document(doc, analysis)
    return analysis, result


def _print_result_summary(result) -> None:
    completed = sum(1 for o in result.outcomes if o.status == ChunkStatus.COMPLETED)
    failed = sum(1 for o in result.outcomes if o.status == ChunkStatus.FAILED)
    aborted = f"，已中止（{result.aborted_reason}）" if result.aborted_reason else ""
    print(f"翻译完成：{completed}/{len(result.outcomes)} 个分段处理，{failed} 个失败{aborted}")


def _guess_title_from_text(text: str) -> str:
    for line in text.splitlines():
        if line.strip():
            return line.lstrip("# ").strip()[:80] or "未命名文章"
    return "未命名文章"


def _post_export(doc, args, export_result) -> None:
    """Spec 11.2-B / 16.3: optional remote-image download + zip packaging."""
    if export_result.md_path is None:
        return
    out_dir = export_result.md_path.parent
    if getattr(args, "images", "keep") == "download":
        import asyncio as _a

        from tech_article_translator.resources import ImageManager

        result = _a.run(
            ImageManager().download_remote_images(doc, out_dir)
        )
        if result.copied:
            print(f"远程图片：下载 {len(result.copied)} 张并改写引用")
        if result.failed:
            print(f"警告：{len(result.failed)} 张远程图片下载失败，引用保留原样")
        if result.copied:
            # 改写后的 doc 重新导出一次 md
            export_result.md_path.write_text(
                __import__(
                    "tech_article_translator.translation.reassembler", fromlist=["reassemble"]
                ).reassemble(doc),
                encoding="utf-8",
            )
    if getattr(args, "zip", False):
        from tech_article_translator.export.zip_exporter import ZipExporter

        zip_path = ZipExporter().pack(export_result)
        if zip_path is not None:
            print(f"已打包：{zip_path}")


def _export_and_copy_images(doc, args, outcomes) -> int:
    from tech_article_translator.export.markdown_exporter import translated_title

    exporter = MarkdownExporter()
    title = translated_title(doc) or _guess_title_from_text(doc.source_text)
    export_result = exporter.export(
        doc, Path(args.output), outcomes=outcomes, filename=title
    )
    if export_result.md_path is None:
        print(f"完整性校验失败，未导出文章文件；报告：{export_result.report_path}")
        return 2
    print(f"导出：{export_result.md_path}")
    print(f"报告：{export_result.report_path}")
    _post_export(doc, args, export_result)

    source_dir = Path(args.input).resolve().parent
    images = ImageManager().copy_local_images(doc, source_dir, Path(args.output))
    if images.copied:
        print(f"本地图片：复制 {len(images.copied)} 张")
        # 引用已被改写为干净路径,重新生成 md(GUI 路径早有此步,CLI 一直缺失)
        from tech_article_translator.translation.reassembler import reassemble

        export_result.md_path.write_text(reassemble(doc), encoding="utf-8")
    if images.renamed:
        print(f"本地图片：重名改存 {len(images.renamed)} 张（内容不同，未覆盖原图）")
    if images.missing:
        print(f"警告：{len(images.missing)} 张本地图片缺失，引用保留原样：{', '.join(images.missing)}")
    return 0


def cmd_translate(args) -> int:
    _load_dotenv()
    setup_logging()
    if getattr(args, "no_db", False) and getattr(args, "resume", None):
        print("--no-db 与 --resume 不能同时使用", file=sys.stderr)
        return 1
    if getattr(args, "no_db", False):
        return _translate_direct(args)
    return _translate_persisted(args)


def _translate_direct(args) -> int:
    text = _read_input(args.input)
    provider = _build_provider(args)
    doc = MarkdownParser().parse(text)
    translatable = sum(1 for n in doc.nodes if n.is_translatable)
    print(f"解析完成：{len(doc.nodes)} 个节点（{translatable} 个可翻译），{len(doc.chapters)} 个章节")

    analyzer = ArticleAnalyzer(provider=provider)
    chunk_config, engine_config = _engine_configs(args)
    engine = TranslationEngine(
        provider=provider,
        terminology=TerminologyManager(),
        chunk_config=chunk_config,
        engine_config=engine_config,
    )
    analysis, result = asyncio.run(_run_pipeline(analyzer, engine, doc))
    _print_result_summary(result)
    export_code = _export_and_copy_images(doc, args, result.outcomes)
    if export_code != 0:
        return export_code
    failed = sum(1 for o in result.outcomes if o.status == ChunkStatus.FAILED)
    return 0 if failed == 0 and not result.aborted_reason else 1


def cmd_fetch(args) -> int:
    _load_dotenv()
    setup_logging()

    async def run():
        from tech_article_translator.parsers.webpage_extractor import (
            ExtractionError,
            WebpageExtractor,
        )

        try:
            article = await WebpageExtractor().fetch_article(args.url)
        except ExtractionError as error:
            print(f"提取失败：{error}")
            return None
        slug = article.title.replace("/", "_")[:60] or "article"
        output = Path(args.output) if args.output else (
            AppSettings().data_dir / "articles" / f"{slug}.md"
        )
        output = Path(str(output))
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(article.markdown + "\n", encoding="utf-8")
        print(f"标题：{article.title}")
        if article.author:
            print(f"作者：{article.author}")
        print(f"已保存：{output}")
        return True

    return 0 if asyncio.run(run()) else 1


async def _fetch_url_text(url: str) -> "tuple[str, str]":
    from tech_article_translator.parsers.webpage_extractor import (
        ExtractionError,
        WebpageExtractor,
    )

    try:
        article = await WebpageExtractor().fetch_article(url)
    except ExtractionError as error:
        raise SystemExit(f"URL 提取失败：{error}")
    return article.markdown + "\n", article.title


async def _pipeline_body(db, args, provider, chunk_config, engine_config):
    manager = TranslationTaskManager(
        provider=provider,
        db=db,
        terminology_manager=await TerminologyRepository(db).to_manager(),
        provider_name=("mock" if (args.mock or args.provider == "mock") else args.provider),
        model_name=getattr(provider.config, "model", "unknown"),
        chunk_config=chunk_config,
        engine_config=engine_config,
    )

    def on_progress(chunk, outcome):
        done = manager.last_task.completed_chunks + manager.last_task.failed_chunks
        total = manager.last_task.total_chunks or 1
        print(f"  [{done}/{total}] {chunk.chunk_id} → {outcome.status.value}")

    if getattr(args, "resume", None):
        article_id = await _resolve_resume_target(db, args)
        checkpoint = await CheckpointManager(db).load(article_id)
        if checkpoint is None:
            print(f"未找到可恢复的任务：{article_id}", file=sys.stderr)
            return None
        print(f"恢复任务：article={article_id}，已完成 chunk 将跳过")
        doc = checkpoint.doc
        if not args.input:
            args.input = checkpoint.article.source_path
        result = await manager.resume(article_id, progress_callback=on_progress)
    else:
        if getattr(args, "url", None):
            text, title_hint = await _fetch_url_text(args.url)
        else:
            text = _read_input(args.input)
            title_hint = _guess_title_from_text(text)
        doc = MarkdownParser().parse(text)
        translatable = sum(1 for n in doc.nodes if n.is_translatable)
        print(f"解析完成：{len(doc.nodes)} 个节点（{translatable} 个可翻译），{len(doc.chapters)} 个章节")
        content_hash = compute_content_hash(text)
        article = Article(
            id=f"a-{content_hash[:12]}",
            title=_guess_title(doc),
            source_type="markdown",
            source_path=str(Path(args.input).resolve()),
            source_url=getattr(args, "url", None),
            original_content=text,
            original_content_hash=content_hash,
        )
        result = await manager.start(article, doc, analysis=None, progress_callback=on_progress)
    return doc, result, manager.last_task


def _translate_persisted(args) -> int:
    provider = _build_provider(args)
    chunk_config, engine_config = _engine_configs(args)
    db_path = Path(args.db) if args.db else AppSettings().database_path
    db = Database(db_path)

    async def pipeline():
        await db.connect()
        try:
            await db.migrate()
            outcome = await _pipeline_body(db, args, provider, chunk_config, engine_config)
            if outcome is not None:
                await _record_url_ledger(db, outcome[2])
            return outcome
        finally:
            await db.close()

    outcome = asyncio.run(pipeline())
    if outcome is None:
        return 1
    doc, result, task = outcome
    _print_result_summary(result)
    args.title_hint = _guess_title_from_text(doc.source_text)
    print(f"任务：{task.id}（状态 {task.status.value}，进度 {task.progress:.0%}）")
    if task.status != TranslationTaskStatus.COMPLETED:
        print(f"可用 --resume 继续未完成的分段（--db {db_path}）")

    export_code = _export_and_copy_images(doc, args, result.outcomes)
    if export_code != 0:
        return export_code
    failed = sum(1 for o in result.outcomes if o.status == ChunkStatus.FAILED)
    return 0 if failed == 0 and not result.aborted_reason else 1


async def _record_url_ledger(db, task) -> None:
    """与 GUI 同一 URL 台账:完成的 URL 翻译留痕,重复处理前可查。"""
    from tech_article_translator.models.task import TranslationTaskStatus
    from tech_article_translator.resources.url_ledger import default_ledger
    from tech_article_translator.storage.repositories.article_repo import ArticleRepository

    if task.status != TranslationTaskStatus.COMPLETED:
        return
    article = await ArticleRepository(db).get(task.article_id)
    if article is None or not article.source_url:
        return
    default_ledger().record(article.source_url)


def _guess_title(doc) -> str:
    for chapter in doc.chapters:
        if chapter.title:
            return chapter.title
    return "Untitled"


async def _resolve_resume_target(db: Database, args) -> str:
    from tech_article_translator.storage.repositories.article_repo import ArticleRepository

    resume_value = args.resume
    if isinstance(resume_value, str):
        return resume_value
    text = _read_input(args.input)
    content_hash = compute_content_hash(text)
    article = await ArticleRepository(db).find_by_hash(content_hash)
    if article is None:
        raise SystemExit("按内容哈希未找到已持久化的文章，请用 --resume <article_id> 指定")
    return article.id


def cmd_inspect(args) -> int:
    text = _read_input(args.input)
    doc = MarkdownParser().parse(text)
    if args.tree:
        for node in doc.nodes:
            depth = 0
            parent = node.parent_id
            while parent:
                depth += 1
                parent = next(
                    (n.parent_id for n in doc.nodes if n.node_id == parent), None
                )
            preview = node.raw.split("\n", 1)[0][:48]
            print(
                f"{'  ' * depth}{node.node_id} {node.node_type.value:<18} "
                f"{node.chapter_id} {node.translation_status.value:<10} {preview}"
            )
    print(f"\n共 {len(doc.nodes)} 个节点，{len(doc.chapters)} 个章节")
    return 0


def cmd_tasks(args) -> int:
    _load_dotenv()
    setup_logging()
    db_path = Path(args.db) if args.db else AppSettings().database_path
    if not db_path.exists():
        print("数据库不存在，先运行一次 translate。")
        return 1

    async def run():
        db = Database(db_path)
        await db.connect()
        await db.migrate()
        try:
            if args.tasks_command == "list":
                tasks = await TaskRepository(db).list_recent(limit=args.limit)
                for task in tasks:
                    print(
                        f"{task.id}  {task.status.value:<10} {task.progress:>5.0%}  "
                        f"{task.completed_chunks}/{task.total_chunks}  "
                        f"{task.provider}/{task.model}  {task.created_at[:19]}"
                    )
                if not tasks:
                    print("（无任务记录）")
                return 0
            task = await TaskRepository(db).get(args.task_id)
            if task is None:
                print(f"任务不存在：{args.task_id}")
                return 1
            chunks = await ChunkRepository(db).load_for_article(task.article_id)
            print(f"任务 {task.id}：{task.status.value} {task.progress:.0%}")
            print(f"模型：{task.provider}/{task.model}  分段：{task.completed_chunks}/{task.total_chunks}")
            if task.error_message:
                print(f"错误：{task.error_message}")
            for chunk in chunks:
                attempts = f" 尝试{chunk.retry_count}" if chunk.retry_count else ""
                error = f"  {chunk.error_message}" if chunk.error_message else ""
                print(f"  {chunk.chunk_id} {chunk.translation_status.value:<10}{attempts}{error}")
            return 0
        finally:
            await db.close()

    return asyncio.run(run())


def cmd_config(args) -> int:
    _load_dotenv()
    setup_logging()

    async def run():
        db_path = Path(args.db) if args.db else AppSettings().database_path
        db = Database(db_path)
        await db.connect()
        await db.migrate()
        try:
            if args.config_command == "set-key":
                import getpass

                key = getpass.getpass(f"输入 {args.provider} 的 API Key（输入不回显）：")
                if not key.strip():
                    print("未输入 Key，已取消。")
                    return 1
                ok = secrets.store_api_key(args.provider, key.strip())
                print("已存入 macOS 钥匙串。" if ok else "钥匙串不可用，Key 未保存。可改用环境变量。")
                return 0 if ok else 1
            if args.config_command == "set":
                if args.key not in _SETTINGS_WHITELIST:
                    print(f"不支持的设置项 {args.key}，可用：{', '.join(sorted(_SETTINGS_WHITELIST))}")
                    return 1
                from tech_article_translator.storage.repositories.settings_repo import (
                    SettingsRepository,
                )

                await SettingsRepository(db).set(args.key, args.value)
                print(f"已保存 {args.key} = {args.value}")
                return 0
            if args.config_command == "get":
                from tech_article_translator.storage.repositories.settings_repo import (
                    SettingsRepository,
                )

                value = await SettingsRepository(db).get(args.key)
                print("（未设置）" if value is None else value)
                return 0
            return 1
        finally:
            await db.close()

    return asyncio.run(run())


def cmd_gui(args) -> int:
    _load_dotenv()
    setup_logging(log_dir=AppSettings().log_dir)
    from PySide6.QtWidgets import QApplication

    from tech_article_translator.storage.database import Database
    from tech_article_translator.ui.main_window import MainWindow
    from tech_article_translator.ui.services import AppService
    from tech_article_translator.ui.workers import AsyncBridge

    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    bridge.start()
    db_path = Path(args.db) if args.db else AppSettings().database_path
    service = AppService(Database(db_path))
    window = None

    def on_error(error):
        print(f"后台任务失败：{error}", file=sys.stderr)

    def initialized(_):
        nonlocal window
        # build pages only after the database is connected: page constructors
        # submit settings queries immediately
        window = MainWindow(service, bridge)
        window.show()

    bridge.submit(service.ensure_schema, initialized, on_error)
    code = app.exec()
    bridge.shutdown()
    return code


def cmd_polish(args) -> int:
    _load_dotenv()
    setup_logging()
    text = _read_input(args.input)

    async def run():
        from tech_article_translator.models import Article, compute_content_hash
        from tech_article_translator.parsers import MarkdownParser
        from tech_article_translator.polishing.polishing_task_manager import (
            PolishingTaskManager,
        )
        from tech_article_translator.providers.factory import build_provider
        from tech_article_translator.providers.mock_provider import MockProvider
        from tech_article_translator.storage.database import Database
        from tech_article_translator.storage.repositories.terminology_repo import (
            TerminologyRepository,
        )
        from tech_article_translator.translation.terminology_manager import TerminologyManager

        if args.mock:
            provider = MockProvider()
            provider_name = "mock"
        else:
            provider = build_provider(args.provider)
            provider_name = args.provider

        db_path = Path(args.db) if args.db else AppSettings().database_path
        db = Database(db_path)
        await db.connect()
        try:
            await db.migrate()
            content_hash = compute_content_hash(text)
            article = Article(
                id=f"p-{content_hash[:12]}",
                title=_guess_title_from_text(text),
                source_type="paste",
                source_path=str(Path(args.input).resolve()),
                original_content=text,
                original_content_hash=content_hash,
            )
            doc = MarkdownParser().parse(text)
            manager = PolishingTaskManager(
                provider=provider,
                db=db,
                terminology_manager=await TerminologyRepository(db).to_manager(),
                provider_name=provider_name,
                model_name=getattr(provider.config, "model", provider_name),
                level=args.level,
                mode=args.mode,
            )

            def on_progress(node, outcome):
                print(f"  [{node.node_id}] {outcome.status.value}")

            result = await manager.start_polish(article, doc, progress_callback=on_progress)
            print(f"润色完成:{result.polished_nodes} 节点成功,{result.failed_nodes} 失败")
            if result.guard_rejections:
                print(f"L1 保护拒绝:{result.guard_rejections} 段(技术准确性保护)")

            # 导出(与翻译路径一致:本地图片复制 + 引用改写 + 可选下载/打包)
            export_code = _export_and_copy_images(doc, args, None)
            if export_code != 0:
                return export_code
            return result
        finally:
            await db.close()

    result = asyncio.run(run())
    if result is None:
        return 1
    return 0 if result.failed_nodes == 0 else 1


def cmd_check(args) -> int:
    _load_dotenv()
    setup_logging()

    async def run():
        from tech_article_translator.storage.repositories.article_repo import ArticleRepository
        from tech_article_translator.ui.services import AppService

        db_path = Path(args.db) if args.db else AppSettings().database_path
        db = Database(db_path)
        await db.connect()
        try:
            await db.migrate()
            text = _read_input(args.input)
            article = await ArticleRepository(db).find_by_hash(compute_content_hash(text))
            if article is None:
                print("该文章尚未翻译入库,请先运行 translate。")
                return None
            service = AppService(db)
            provider = None
            if args.semantic:
                provider = _build_provider(args)
            report = await service.run_quality_checks(
                article.id, with_semantic=args.semantic, provider=provider
            )
            print(f"文章:{article.id}《{article.title}》")
            print(f"质量结论:{report['quality_summary']}(passed={report['passed']})")
            for issue in report["structure"]:
                print(f"  [结构/{issue['severity']}] {issue['code']} @ {issue['node_id']}: {issue['message']}")
            for issue in report["terminology_issues"]:
                print(f"  [术语/{issue['severity']}] {issue['code']} @ {issue['node_id']}: {issue['message']}")
            for issue in report["semantic"]:
                print(f"  [语义/{issue['severity']}] {issue['type']} @ {issue['node_id']}: 建议 {issue['suggestion']}")
            if args.out:
                Path(args.out).write_text(
                    __import__("json").dumps(report, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                print(f"报告已写入:{args.out}")
            return report
        finally:
            await db.close()

    report = asyncio.run(run())
    if report is None:
        return 1
    return 0 if report["passed"] else 2


def build_arg_parser() -> argparse.ArgumentParser:
    arg_parser = argparse.ArgumentParser(
        prog="tech-article-translator",
        description="AI 英文技术文章翻译工作台（Phase 2 CLI）",
    )
    sub = arg_parser.add_subparsers(dest="command", required=True)

    translate = sub.add_parser("translate", help="翻译一篇 Markdown 文章（默认持久化，可断点续传）")
    translate.add_argument("input", help="输入 Markdown 文件路径")
    translate.add_argument("-o", "--output", default="data/exports/article", help="输出目录")
    translate.add_argument("--provider", default="openai", choices=["openai", "deepseek", "glm", "mock"])
    translate.add_argument("--mock", action="store_true", help="使用 Mock Provider")
    translate.add_argument("--style", default="professional", choices=STYLES)
    translate.add_argument("--custom-prompt", default=None, help="自定义提示词文件（配合 --style custom）")
    translate.add_argument("--target-tokens", type=int, default=3800, help="每分段目标 token 数")
    translate.add_argument("--max-input-tokens", type=int, default=60000)
    translate.add_argument("--db", default=None, help="SQLite 路径（默认 data/database/tat.sqlite3）")
    translate.add_argument("--no-db", action="store_true", help="不落库，直接翻译（Phase 1 行为）")
    translate.add_argument(
        "--resume", nargs="?", const=True, default=None,
        help="恢复未完成任务（可选 article_id，默认按输入内容哈希匹配）",
    )
    translate.add_argument("--url", default=None, help="从 URL 抓取文章(优先于输入文件)")
    translate.add_argument(
        "--images", default="keep", choices=["keep", "download"],
        help="远程图片处理:保留 URL(默认)或下载到本地并改写引用",
    )
    translate.add_argument("--zip", action="store_true", help="导出后打包为 article.zip")
    translate.set_defaults(func=cmd_translate)

    fetch = sub.add_parser("fetch", help="从 URL 提取文章并保存为 Markdown")
    fetch.add_argument("url")
    fetch.add_argument("-o", "--output", default=None, help="输出 .md 路径(默认 data/articles/<slug>.md)")
    fetch.set_defaults(func=cmd_fetch)

    polish = sub.add_parser("polish", help="中文机翻文章润色")
    polish.add_argument("input", help="中文机翻文章路径(.md)")
    polish.add_argument("-o", "--output", default="data/exports/polished", help="输出目录")
    polish.add_argument("--level", default="standard", choices=["light", "standard", "deep"])
    polish.add_argument(
        "--mode", default="fulltext", choices=["fulltext", "segment"],
        help="fulltext=整章自由重写+事后校验(默认);segment=逐段润色",
    )
    polish.add_argument("--provider", default="deepseek", choices=["openai", "deepseek", "glm", "mock"])
    polish.add_argument("--mock", action="store_true")
    polish.add_argument("--db", default=None)
    polish.set_defaults(func=cmd_polish)

    check = sub.add_parser("check", help="质量检查(结构/图片/术语,--semantic 加语义检查)")
    check.add_argument("input", help="原文 Markdown 路径(按内容哈希定位已译文章)")
    check.add_argument("--semantic", action="store_true", help="调用模型做语义检查")
    check.add_argument("--provider", default="openai", choices=["openai", "deepseek", "mock"])
    check.add_argument("--mock", action="store_true")
    check.add_argument("--db", default=None)
    check.add_argument("--out", default=None, help="报告 JSON 输出路径")
    check.set_defaults(func=cmd_check)

    gui = sub.add_parser("gui", help="启动桌面界面")
    gui.add_argument("--db", default=None)
    gui.set_defaults(func=cmd_gui)

    inspect = sub.add_parser("inspect", help="查看解析后的节点树")
    inspect.add_argument("input", help="输入 Markdown 文件路径")
    inspect.add_argument("--tree", action="store_true")
    inspect.set_defaults(func=cmd_inspect)

    tasks = sub.add_parser("tasks", help="查看持久化任务")
    tasks_sub = tasks.add_subparsers(dest="tasks_command", required=True)
    tasks_list = tasks_sub.add_parser("list", help="最近任务列表")
    tasks_list.add_argument("--limit", type=int, default=20)
    tasks_list.add_argument("--db", default=None)
    tasks_list.set_defaults(func=cmd_tasks)
    tasks_show = tasks_sub.add_parser("show", help="任务详情（chunk 状态）")
    tasks_show.add_argument("task_id")
    tasks_show.add_argument("--db", default=None)
    tasks_show.set_defaults(func=cmd_tasks)

    config = sub.add_parser("config", help="配置 API Key 与设置")
    config_sub = config.add_subparsers(dest="config_command", required=True)
    config_key = config_sub.add_parser("set-key", help="把 API Key 存入钥匙串")
    config_key.add_argument("provider", choices=["openai", "deepseek"])
    config_key.add_argument("--db", default=None)
    config_key.set_defaults(func=cmd_config)
    config_set = config_sub.add_parser("set", help="保存设置项")
    config_set.add_argument("key")
    config_set.add_argument("value")
    config_set.add_argument("--db", default=None)
    config_set.set_defaults(func=cmd_config)
    config_get = config_sub.add_parser("get", help="读取设置项")
    config_get.add_argument("key")
    config_get.add_argument("--db", default=None)
    config_get.set_defaults(func=cmd_config)
    return arg_parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        return args.func(args)
    except SystemExit as error:
        if error.code and isinstance(error.code, str):
            print(error.code, file=sys.stderr)
            return 1
        raise
    except TranslationAppError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 1
