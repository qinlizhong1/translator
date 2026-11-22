"""Prompt assembly. The 15 translation rules below are verbatim from the
spec (需求 9.3) and must not be edited.
"""

import json

from pydantic import BaseModel

from tech_article_translator.models import TerminologyEntry, TranslationChunk

TRANSLATION_RULES = """1. 忠实原文，不改变原意。
2. 不随意删减内容。
3. 不擅自增加原文没有的解释。
4. 不遗漏任何有效信息。
5. 使用符合中文阅读习惯的表达方式。
6. 避免逐字直译和翻译腔。
7. 专业技术术语严格遵循提供的术语表。
8. 同一术语全文保持一致。
9. 保留原文中的技术逻辑和因果关系。
10. 保留代码、变量名、函数名和技术标识符。
11. 不随意改变数字、单位、命令和示例。
12. 不修改受保护的 Markdown 结构。
13. 不输出无关说明。
14. 不擅自添加总结。
15. 不改变原文段落的逻辑顺序。"""

STYLE_PRESETS: dict[str, str] = {
    "professional": "翻译风格：专业准确的技术文体，用词严谨，表述精炼。",
    "natural": "翻译风格：自然流畅的现代中文表达，避免生硬直译，兼顾技术准确性。",
    "faithful": "翻译风格：忠实原文结构，尽量贴近原文表述，仅在必要处调整语序。",
    "popular": "翻译风格：技术科普文体，通俗易懂，面向初学者，但不得引入原文没有的信息。",
}

_PLACEHOLDER_RULES = """占位符规则：
- 文本中形如 ⟦P0⟧、⟦P1⟧ 的标记是受保护内容（代码、公式、链接地址、HTML 标签等）的占位符。
- 占位符必须原样保留在译文中，不得翻译、改写、增删或调换位置。
- 不得把占位符展开为其内容。"""

_ROLE = "你是一名资深计算机技术翻译专家，熟悉计算机体系结构、操作系统、计算机网络、数据库、编程语言、分布式系统、人工智能等技术领域。请将英文技术内容翻译成自然、准确、专业的中文。"

_JSON_CONTRACT = """输出必须是一个 JSON 对象，结构如下：
{
  "chunk_id": "<原样返回给出的 chunk_id>",
  "translations": [
    {"segment_id": "<原样返回给出的 segment_id>", "translated_text": "<该片段的中文译文>"}
  ],
  "issues": ["如原文存在歧义或无法确定的内容，在此说明；没有则为空数组"]
}
- translations 必须覆盖输入的每一个 segment，不得遗漏、不得新增。
- 只输出 JSON，不要输出任何其他文字。"""


class TranslationContext(BaseModel):
    article_summary: str = ""
    chapter_title: str = ""
    chapter_summary: str = ""
    previous_context: str = ""
    terminology: list[TerminologyEntry] = []
    style: str = "professional"
    custom_prompt: str | None = None


class PromptManager:
    def build_translation(
        self, chunk: TranslationChunk, context: TranslationContext
    ) -> tuple[str, str]:
        system = "\n\n".join(
            part
            for part in (
                _ROLE,
                TRANSLATION_RULES,
                self._style_text(context),
                _PLACEHOLDER_RULES,
                _JSON_CONTRACT,
            )
            if part
        )

        lines = ["请翻译以下片段。", ""]
        if context.article_summary:
            lines.append(f"【全文摘要】{context.article_summary}")
        if context.chapter_title:
            lines.append(f"【当前章节】{context.chapter_title}")
        if context.chapter_summary:
            lines.append(f"【章节摘要】{context.chapter_summary}")
        if context.previous_context:
            lines.append(f"【前文上下文】{context.previous_context}")
        if context.terminology:
            table = "\n".join(
                f"- {entry.source_term} → {entry.target_term}"
                + (f"（{(entry.description or '').strip()[:40]}）" if (entry.description or "").strip() else "")
                for entry in context.terminology
            )
            lines.append(f"【术语表（必须严格遵守）】\n{table}")
        if any(segment.kind == "table_cell" for segment in chunk.segments):
            lines.append(
                "【提示】本片段包含表格单元格（segment_id 形如 r行c列），"
                "请结合整表的行列语义翻译，保持单元格简短、行列对应。"
            )
        segments_payload = [
            {"segment_id": segment.segment_id, "text": segment.text}
            for segment in chunk.segments
        ]
        lines.append(f"【chunk_id】{chunk.chunk_id}")
        lines.append("【待翻译片段】")
        lines.append(json.dumps(segments_payload, ensure_ascii=False, indent=2))
        return system, "\n".join(lines)

    @staticmethod
    def _style_text(context: TranslationContext) -> str:
        if context.style == "custom":
            return context.custom_prompt or STYLE_PRESETS["professional"]
        return STYLE_PRESETS.get(context.style, STYLE_PRESETS["professional"])

    def build_analysis(
        self,
        chapter_title: str,
        chapter_text: str,
        chapter_ids: list[str] | None = None,
    ) -> tuple[str, str]:
        system = (
            "你是技术文档分析专家。请分析给出的技术文章章节（可能是英文原文，"
            "也可能是中文译文），提取主题、技术领域、摘要和重要术语。只输出 JSON。"
        )
        contract = {
            "article_title": "文章标题（取正文第一个 Markdown 标题；禁止使用图片、链接等非标题内容；找不到才推断）",
            "domain": "技术领域",
            "summary": "内容摘要",
            "translation_style": "建议翻译风格，从 professional/natural/faithful/popular 中选择",
            "chapters": [
                {
                    "chapter_id": "章节 ID（原样返回给出的章节 ID）",
                    "title": "章节标题",
                    "summary": "章节摘要",
                }
            ],
            "terminology": [
                {
                    "source": "英文术语",
                    "target": "建议中文译名",
                    "description": "术语含义",
                }
            ],
        }
        id_lines = "\n".join(f"【章节 ID】{cid}" for cid in (chapter_ids or []))
        user = (
            f"请分析以下章节，输出 JSON。chapters 数组必须覆盖给出的每一个章节 ID。\n\n"
            f"{id_lines}\n"
            f"【章节标题】{chapter_title}\n\n"
            f"【JSON 结构】\n{json.dumps(contract, ensure_ascii=False, indent=2)}\n\n"
            f"【章节内容】\n{chapter_text}"
        )
        return system, user

    def build_analysis_merge(
        self, chapter_summaries: list[tuple[str, str, str]]
    ) -> tuple[str, str]:
        system = (
            "你是技术文档分析专家。以下是长文章各章节的摘要，请汇总为全局分析结果。只输出 JSON，"
            "结构与分析单个章节时相同（article_title/domain/summary/translation_style/chapters/terminology）。"
            "术语表需要合并去重；同一英文术语出现多个不同中文译名时，全部保留并在 description 中说明冲突。"
        )
        parts = [
            f"[{chapter_id}] {title}: {summary}"
            for chapter_id, title, summary in chapter_summaries
        ]
        user = "请汇总以下章节摘要：\n\n" + "\n".join(parts)
        return system, user

    def build_context_summary(
        self, prev_text: str, prev_translation: str, max_chars: int
    ) -> tuple[str, str]:
        system = (
            "你是翻译助手。请把给出的原文与译文压缩为一段不超过指定字数的中文摘要，"
            "必须保留关键技术事实、术语和指代对象，不要添加评论。只输出摘要文本。"
        )
        user = (
            f"【摘要长度限制】{max_chars} 字\n\n"
            f"【原文】\n{prev_text}\n\n【译文】\n{prev_translation}"
        )
        return system, user

    def build_check(
        self,
        source: str,
        translation: str,
        terminology: list[TerminologyEntry],
        batch_items: list[dict] | None = None,
    ) -> tuple[str, str]:
        system = (
            "你是翻译质量审校专家。请检查译文是否存在：遗漏信息、错误翻译、技术概念混淆、"
            "术语不一致、语义反转、擅自扩展、明显英文残留、不自然的中文表达。"
            '只输出 JSON：{"issues": [{"node_id": "...", "type": "...", "source": "...", '
            '"current": "...", "suggestion": "...", "severity": "high|medium|low"}]}。'
            "没有问题则输出 {\"issues\": []}。你只能提出建议，不得改写译文。"
        )
        terms = "\n".join(
            f"- {entry.source_term} → {entry.target_term}" for entry in terminology
        )
        if batch_items:
            segments = "\n\n".join(
                f"[{item['node_id']}]\n原文:{item['source']}\n译文:{item['current']}"
                for item in batch_items
            )
            user = (
                f"【术语表】\n{terms or '（无）'}\n\n"
                f"【待检查分段】(node_id 标注在方括号中,逐段检查)\n{segments}"
            )
        else:
            user = (
                f"【术语表】\n{terms or '（无）'}\n\n【原文】\n{source}\n\n【译文】\n{translation}"
            )
        return system, user


PROMPT_MANAGER = PromptManager()
