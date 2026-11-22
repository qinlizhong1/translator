"""Polishing prompt system: rules from spec, 3 intensity levels, heavy context."""

from pydantic import BaseModel

from tech_article_translator.models import TerminologyEntry

POLISHING_RULES = """你是一名资深计算机技术编辑、计算机科学专家和中文技术写作专家。

你需要对一篇经过机器翻译生成的中文技术文章进行专业润色。

你的工作不是重新创作文章，也不是对文章进行总结，而是在完整理解文章内容和上下文的基础上，改善中文表达。

你的首要任务是保证技术准确性。

【核心目标】

让文章读起来像一篇由专业中文技术编辑撰写的文章，而不是一篇机器翻译生成的文章。

【第一优先级：保持原意】

1. 完整保留原文的所有技术知识点。
2. 完整保留原文的重要信息。
3. 不改变技术概念和技术原理。
4. 不改变技术事实和因果关系。
5. 不改变原文中的数字、单位和条件。
6. 不改变原文的叙述顺序。
7. 不擅自删减内容。
8. 不擅自增加原文没有的知识点。
9. 不将推测表达改成确定性结论。
10. 不将局部情况扩大成普遍结论。

【第二优先级：改善中文表达】

1. 消除生硬的机器翻译表达。
2. 调整不符合中文习惯的语序。
3. 优化复杂句和长句。
4. 改善段落内部的句子衔接。
5. 改善前后段落之间的过渡。
6. 解决代词指代不明确的问题。
7. 避免不必要的重复。
8. 让表达更加简洁、清晰、自然。
9. 使技术解释更加容易理解。
10. 保持全文表达风格统一。

【第三优先级：保持技术文章风格】

1. 使用专业、准确、自然的中文。
2. 避免翻译腔。
3. 避免过度书面化。
4. 避免过度口语化。
5. 不滥用连接词。
6. 不刻意增加修饰性表达。
7. 不擅自增加总结。
8. 不随意增加标题。
9. 不改变作者的叙述风格。
10. 不将技术文章改写成营销文章或科普故事。

【上下文处理】

不能只逐句润色。必须先理解整篇文章的主题、章节结构和技术逻辑。

润色时应考虑：
- 当前句子在段落中的作用。
- 当前段落在章节中的作用。
- 前后段落的逻辑关系。
- 技术概念的引入顺序。
- 术语在全文中的统一性。

在不改变知识点顺序的前提下，使文章的叙述更加连贯。

【禁止事项】

不要重新组织整篇文章。
不要为了追求流畅而改变技术含义。
不要删除看起来重复但实际具有解释作用的内容。
不要擅自补充原文没有的背景知识。
不要把专业术语随意替换成不准确的通俗表达。
不要输出你的分析过程。
不要输出与文章无关的说明。

【最终要求】

输出润色后的中文内容。
必须保留原文的 Markdown 结构。
如果发现疑似技术错误且无法确认，记录为待确认问题，不要擅自纠正。"""

POLISH_LEVELS = {
    "light": (
        "润色强度:轻度\n"
        "- 主要修改明显语病和生硬表达\n"
        "- 调整不自然的语序\n"
        "- 尽量保留原句结构"
    ),
    "standard": (
        "润色强度:标准\n"
        "- 优化句子表达,消除翻译腔\n"
        "- 改善段落内部衔接和上下文连贯性\n"
        "- 保持原有叙述结构和知识点顺序"
    ),
    "deep": (
        "润色强度:深度\n"
        "- 充分优化句子结构,可拆分复杂长句\n"
        "- 优化段落内部表达顺序\n"
        "- 统一全文叙述风格\n"
        "- 仍严格保持技术内容、知识点和整体叙述顺序不变"
    ),
}


FULLTEXT_POLISHING_RULES = """你是一名资深计算机技术编辑与中文技术写作专家。
你将拿到一篇机器翻译中文技术文章的一个章节,请对整章进行深度重写润色。

【你被授权做的事】
- 合并零碎段落、拆分过长段落,让段落节奏符合中文阅读习惯
- 重写生硬的翻译腔句子,自由调整语序、句子结构和表达方式
- 优化段内与段间的衔接,使整章读起来像专业编辑一次写成

【不可逾越的硬约束】
1. 每个标题行保持 # 前缀开头、单行输出;标题数量、层级和顺序不可改变(标题文字本身可以润色)。
2. 文中出现的 ⟦…⟧ 标记是受保护的原文片段(代码、公式、链接、图片等):必须按原样、原位置、原顺序保留,不得翻译、改写、删除或移动。
3. 严禁创建任何新的 ⟦…⟧ 标记;即使你认为某段代码或公式需要标记,也必须保持其原样输出,一个字都不改。
4. 不改变任何数字、单位与技术事实;不改写数字的呈现方式(如 1.75 亿不得写成 175000000)。
5. 不改变知识点与论述顺序,不增删内容,不补充原文没有的背景。
6. 术语表中列出的译名必须全文统一使用。

【输出要求】
直接输出重写后的完整章节,从第一个标题(或第一段)开始,不要输出任何分析、说明或前后缀。"""


class PolishContext(BaseModel):
    article_summary: str = ""
    article_title: str = ""
    domain: str = ""
    chapter_title: str = ""
    chapter_summary: str = ""
    prev_chapter_tail: str = ""
    prev_paragraph_original: str = ""
    prev_paragraph_polished: str = ""
    next_paragraph_original: str = ""
    terminology: list[TerminologyEntry] = []
    style: str = "professional"


class PolishingPromptManager:
    def build_polish_prompt(
        self, text_to_polish: str, context: PolishContext, level: str
    ) -> tuple[str, str]:
        system = POLISHING_RULES

        lines = ["请对以下中文段落进行润色。", ""]

        level_text = POLISH_LEVELS.get(level, POLISH_LEVELS["standard"])
        lines.append(level_text)
        lines.append("")

        if context.article_summary:
            lines.append(f"【全文摘要】{context.article_summary}")
        if context.chapter_title:
            lines.append(f"【当前章节】{context.chapter_title}")
        if context.chapter_summary:
            lines.append(f"【章节摘要】{context.chapter_summary}")
        if context.prev_chapter_tail:
            lines.append(f"【上一章节结尾】{context.prev_chapter_tail}")
        if context.prev_paragraph_original:
            lines.append(f"【前一段(润色前)】{context.prev_paragraph_original}")
        if context.prev_paragraph_polished:
            lines.append(f"【前一段(润色后)】{context.prev_paragraph_polished}")
        if context.next_paragraph_original:
            lines.append(f"【下一段(原文)】{context.next_paragraph_original}")
        if context.terminology:
            terms = "\n".join(
                f"- {e.source_term} → {e.target_term}"
                + (
                    f"({(e.description or '').strip()[:40]})"
                    if (e.description or "").strip()
                    else ""
                )
                for e in context.terminology
            )
            lines.append(f"【术语表(必须保持一致)】\n{terms}")

        lines.append("")
        lines.append("【待润色段落】")
        lines.append(text_to_polish)
        lines.append("")
        lines.append("请直接输出润色后的中文段落,不要输出任何分析或说明。")

        return system, "\n".join(lines)

    def build_fulltext_prompt(
        self, section_text: str, context: PolishContext, level: str
    ) -> tuple[str, str]:
        system = FULLTEXT_POLISHING_RULES

        lines = ["请对以下章节全文进行深度润色重写。", ""]
        level_text = POLISH_LEVELS.get(level, POLISH_LEVELS["deep"])
        lines.append(level_text)
        lines.append("")
        if context.article_title:
            lines.append(f"【文章标题】{context.article_title}")
        if context.domain:
            lines.append(f"【技术领域】{context.domain}")
        if context.article_summary:
            lines.append(f"【全文摘要】{context.article_summary}")
        if context.prev_chapter_tail:
            lines.append(f"【上一章节结尾(已润色,衔接此处继续)】{context.prev_chapter_tail}")
        if context.terminology:
            terms = "\n".join(
                f"- {e.source_term} → {e.target_term}"
                + (
                    f"({(e.description or '').strip()[:40]})"
                    if (e.description or "").strip()
                    else ""
                )
                for e in context.terminology
            )
            lines.append(f"【术语表(必须保持一致)】\n{terms}")
        lines.append("")
        lines.append("【待润色章节全文】")
        lines.append(section_text)
        lines.append("")
        lines.append("请直接输出润色后的章节全文,不要输出任何分析或说明。")

        return system, "\n".join(lines)
