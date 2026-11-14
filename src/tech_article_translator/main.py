"""Command-line entry point.

translate: file -> parse -> analyze -> chunk -> translate -> export
inspect : print the parsed node tree for debugging
"""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from tech_article_translator.core.config import EngineConfig, ProviderConfig
from tech_article_translator.core.exceptions import TranslationAppError
from tech_article_translator.core.logger import setup_logging
from tech_article_translator.export import MarkdownExporter
from tech_article_translator.models import ChunkStatus, ChunkConfig
from tech_article_translator.parsers import MarkdownParser
from tech_article_translator.providers.base import BaseLLMProvider
from tech_article_translator.providers.mock_provider import MockProvider
from tech_article_translator.translation.analyzer import ArticleAnalyzer
from tech_article_translator.translation.terminology_manager import TerminologyManager
from tech_article_translator.translation.translation_engine import TranslationEngine

logger = logging.getLogger("tech_article_translator.cli")

STYLES = ("professional", "natural", "faithful", "popular", "custom")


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
    if args.provider != "openai":
        raise SystemExit(f"不支持的 provider：{args.provider}（当前支持 openai / mock）")
    config = ProviderConfig.from_env("openai")
    if not config.api_key:
        raise SystemExit(
            "未配置 API Key：请设置环境变量 TAT_OPENAI_API_KEY（或写入 .env）"
        )
    from tech_article_translator.providers.openai_provider import OpenAIProvider

    return OpenAIProvider(config)


def _read_input(path: str) -> str:
    file_path = Path(path)
    if not file_path.exists():
        raise SystemExit(f"输入文件不存在：{file_path}")
    try:
        return file_path.read_text(encoding="utf-8")
    except UnicodeDecodeError as error:
        raise SystemExit(f"文件不是有效的 UTF-8 编码：{file_path}（{error}）") from error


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


def cmd_translate(args) -> int:
    _load_dotenv()
    setup_logging()
    text = _read_input(args.input)

    provider = _build_provider(args)
    parser = MarkdownParser()
    doc = parser.parse(text)
    translatable = sum(1 for n in doc.nodes if n.is_translatable)
    print(f"解析完成：{len(doc.nodes)} 个节点（{translatable} 个可翻译），{len(doc.chapters)} 个章节")

    analyzer = ArticleAnalyzer(provider=provider)

    custom_prompt = None
    style = args.style
    if args.custom_prompt:
        custom_prompt = Path(args.custom_prompt).read_text(encoding="utf-8")
        style = "custom"

    engine = TranslationEngine(
        provider=provider,
        terminology=TerminologyManager(),
        chunk_config=ChunkConfig(
            max_input_tokens=args.max_input_tokens,
            target_tokens_per_chunk=args.target_tokens,
        ),
        engine_config=EngineConfig(style=style, custom_prompt=custom_prompt),
    )
    analysis, result = asyncio.run(_run_pipeline(analyzer, engine, doc))

    completed = sum(1 for o in result.outcomes if o.status == ChunkStatus.COMPLETED)
    failed = sum(1 for o in result.outcomes if o.status == ChunkStatus.FAILED)
    aborted = f"，已中止（{result.aborted_reason}）" if result.aborted_reason else ""
    print(f"翻译完成：{completed}/{len(result.outcomes)} 个分段成功，{failed} 个失败{aborted}")

    exporter = MarkdownExporter()
    export_result = exporter.export(doc, Path(args.output), outcomes=result.outcomes)
    if export_result.md_path is None:
        print(f"完整性校验失败，未导出文章文件；报告：{export_result.report_path}")
        return 2
    print(f"导出：{export_result.md_path}")
    print(f"报告：{export_result.report_path}")
    return 0 if failed == 0 and not result.aborted_reason else 1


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


def build_arg_parser() -> argparse.ArgumentParser:
    arg_parser = argparse.ArgumentParser(
        prog="tech-article-translator",
        description="AI 英文技术文章翻译工作台（Phase 1 CLI）",
    )
    sub = arg_parser.add_subparsers(dest="command", required=True)

    translate = sub.add_parser("translate", help="翻译一篇 Markdown 文章")
    translate.add_argument("input", help="输入 Markdown 文件路径")
    translate.add_argument("-o", "--output", default="data/exports/article", help="输出目录")
    translate.add_argument("--provider", default="openai", choices=["openai", "mock"])
    translate.add_argument("--mock", action="store_true", help="使用 Mock Provider")
    translate.add_argument("--style", default="professional", choices=STYLES)
    translate.add_argument("--custom-prompt", default=None, help="自定义提示词文件（配合 --style custom）")
    translate.add_argument("--target-tokens", type=int, default=2800, help="每分段目标 token 数")
    translate.add_argument("--max-input-tokens", type=int, default=60000)
    translate.set_defaults(func=cmd_translate)

    inspect = sub.add_parser("inspect", help="查看解析后的节点树")
    inspect.add_argument("input", help="输入 Markdown 文件路径")
    inspect.add_argument("--tree", action="store_true")
    inspect.set_defaults(func=cmd_inspect)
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
