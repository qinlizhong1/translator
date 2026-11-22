import csv

from tech_article_translator.models import (
    TerminologyEntry,
    TerminologyScope,
    TranslationChunk,
)
from tech_article_translator.translation.terminology_manager import TerminologyManager


def entry(source: str, target: str, scope: TerminologyScope = TerminologyScope.GLOBAL,
          priority: int = 0, enabled: bool = True, domain: str = "") -> TerminologyEntry:
    return TerminologyEntry(
        id=f"t-{source}",
        source_term=source,
        target_term=target,
        scope=scope,
        priority=priority,
        enabled=enabled,
        domain=domain,
    )


class TestSelectForText:
    def test_only_matching_terms_selected(self):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存"))
        manager.add(entry("Garbage Collection", "垃圾回收"))
        selected = manager.select_for_text("The cache stores data. Nothing about GC here.")
        assert [t.source_term for t in selected] == ["Cache"]

    def test_whole_word_matching_case_insensitive(self):
        manager = TerminologyManager()
        manager.add(entry("Thread", "线程"))
        # "threaded" should NOT match "Thread"
        assert manager.select_for_text("a threaded program") == []
        # "THREAD" uppercase should match
        assert manager.select_for_text("the THREAD pool") == [
            entry("Thread", "线程")
        ] or len(manager.select_for_text("the THREAD pool")) == 1

    def test_article_scope_overrides_global(self):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存"))
        manager.add(entry("Cache", "文章专属译名", scope=TerminologyScope.ARTICLE))
        selected = manager.select_for_text("cache line")
        assert len(selected) == 1
        assert selected[0].target_term == "文章专属译名"

    def test_priority_within_same_scope(self):
        manager = TerminologyManager()
        manager.add(entry("Cache Hit", "缓存命中", priority=1))
        manager.add(entry("Cache", "缓存", priority=5))
        selected = manager.select_for_text("cache hit on the cache")
        assert [t.source_term for t in selected] == ["Cache", "Cache Hit"]

    def test_disabled_entries_not_selected(self):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存", enabled=False))
        assert manager.select_for_text("cache") == []

    def test_longer_terms_first_within_same_priority(self):
        manager = TerminologyManager()
        manager.add(entry("Cache Line", "缓存行"))
        manager.add(entry("Cache", "缓存"))
        selected = manager.select_for_text("cache line")
        assert selected[0].source_term == "Cache Line"


class TestCrud:
    def test_add_update_remove_list(self):
        manager = TerminologyManager()
        e = entry("Cache", "缓存")
        manager.add(e)
        assert manager.list_entries() == [e]
        manager.update(e.id, target_term="高速缓存")
        assert manager.list_entries()[0].target_term == "高速缓存"
        manager.remove(e.id)
        assert manager.list_entries() == []

    def test_list_by_scope(self):
        manager = TerminologyManager()
        manager.add(entry("A", "甲"))
        manager.add(entry("B", "乙", scope=TerminologyScope.ARTICLE))
        assert len(manager.list_entries(scope=TerminologyScope.GLOBAL)) == 1
        assert len(manager.list_entries(scope=TerminologyScope.ARTICLE)) == 1


class TestConflicts:
    def test_same_scope_same_source_different_target(self):
        manager = TerminologyManager()
        first = entry("Cache", "缓存")
        second = entry("Cache", "高速缓存").model_copy(update={"id": "t-Cache-2"})
        manager.add(first)
        manager.add(second)
        conflicts = manager.detect_conflicts()
        assert len(conflicts) == 1
        pair = conflicts[0]
        assert {pair[0].target_term, pair[1].target_term} == {"缓存", "高速缓存"}

    def test_different_scope_not_conflict(self):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存"))
        manager.add(entry("Cache", "文章译名", scope=TerminologyScope.ARTICLE))
        assert manager.detect_conflicts() == []


class TestCsv:
    def test_roundtrip(self, tmp_path):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存", priority=3, domain="体系结构"))
        manager.add(entry("Thread", "线程", scope=TerminologyScope.ARTICLE))
        path = tmp_path / "terms.csv"
        exported = manager.export_csv(path)
        assert exported == 2

        fresh = TerminologyManager()
        imported = fresh.import_csv(path)
        assert imported == 2
        entries = {e.source_term: e for e in fresh.list_entries()}
        assert entries["Cache"].target_term == "缓存"
        assert entries["Cache"].priority == 3
        assert entries["Cache"].domain == "体系结构"
        assert entries["Thread"].scope == TerminologyScope.ARTICLE

    def test_export_scope_filter(self, tmp_path):
        manager = TerminologyManager()
        manager.add(entry("A", "甲"))
        manager.add(entry("B", "乙", scope=TerminologyScope.ARTICLE))
        path = tmp_path / "terms.csv"
        assert manager.export_csv(path, scope=TerminologyScope.ARTICLE) == 1
        with path.open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        assert [row["source_term"] for row in rows] == ["B"]


class TestSnapshot:
    def test_snapshot_for_chunk_selects_from_source_text(self):
        manager = TerminologyManager()
        manager.add(entry("Cache", "缓存"))
        manager.add(entry("Thread", "线程"))
        chunk = TranslationChunk(
            chunk_id="c001",
            article_id="a1",
            chapter_id="ch000",
            sequence=1,
            source_node_ids=[],
            source_text="The cache is warm.",
        )
        snapshot = manager.snapshot_for_chunk(chunk)
        assert [t.source_term for t in snapshot] == ["Cache"]


class TestCsvTwoColumnImport:
    def _write(self, tmp_path, content: str):
        path = tmp_path / "terms.csv"
        path.write_text(content, encoding="utf-8")
        return path

    def test_chinese_headers_two_columns(self, tmp_path):
        path = self._write(tmp_path, "英文,中文\nCache Line,缓存行\nThread,线程\n")
        manager = TerminologyManager()
        assert manager.import_csv(path) == 2
        entries = {e.source_term: e for e in manager.list_entries()}
        assert entries["Cache Line"].target_term == "缓存行"
        assert entries["Thread"].scope.value == "global"  # 缺省作用域

    def test_english_alias_headers(self, tmp_path):
        path = self._write(tmp_path, "English,Chinese\nCache,缓存\n")
        manager = TerminologyManager()
        assert manager.import_csv(path) == 1

    def test_headerless_two_columns(self, tmp_path):
        path = self._write(tmp_path, "Cache Line,缓存行\nThread,线程\n")
        manager = TerminologyManager()
        assert manager.import_csv(path) == 2
        assert manager.list_entries()[0].source_term == "Cache Line"

    def test_headerless_first_row_is_data_not_swallowed(self, tmp_path):
        path = self._write(tmp_path, "Cache,缓存\n")
        manager = TerminologyManager()
        assert manager.import_csv(path) == 1
        assert manager.list_entries()[0].source_term == "Cache"

    def test_full_standard_header_still_works(self, tmp_path):
        path = self._write(
            tmp_path,
            "source_term,target_term,scope,domain,description,priority,enabled\n"
            "Cache,缓存,global,体系结构,说明,3,true\n",
        )
        manager = TerminologyManager()
        assert manager.import_csv(path) == 1
        entry = manager.list_entries()[0]
        assert entry.priority == 3 and entry.domain == "体系结构"


class TestCsvEncoding:
    def test_bom_header_still_recognized(self, tmp_path):
        path = tmp_path / "bom.csv"
        path.write_bytes("英文,中文\nCache,缓存\n".encode("utf-8-sig"))
        manager = TerminologyManager()
        assert manager.import_csv(path) == 1
        assert manager.list_entries()[0].source_term == "Cache"  # 表头没被当成数据

    def test_gbk_encoded_file_imports(self, tmp_path):
        path = tmp_path / "gbk.csv"
        path.write_bytes("英文,中文\nCache Line,缓存行\n".encode("gbk"))
        manager = TerminologyManager()
        assert manager.import_csv(path) == 1
        assert manager.list_entries()[0].target_term == "缓存行"

    def test_import_zero_when_format_unknown(self, tmp_path):
        path = tmp_path / "odd.csv"
        path.write_text("只有一列\n", encoding="utf-8")
        assert TerminologyManager().import_csv(path) == 0


class TestMatchTarget:
    def test_match_target_matches_chinese_translation_name(self):
        from tech_article_translator.models import TerminologyEntry

        mgr = TerminologyManager()
        mgr.add(
            TerminologyEntry(
                id="t1", source_term="cache line", target_term="缓存行"
            )
        )
        # 中文文本里只有译名出现;润色场景需按译名带出条目
        selected = mgr.select_for_text("缓存行是内存传输的基本单位。", match_target=True)
        assert [e.id for e in selected] == ["t1"]

    def test_default_matching_unchanged_for_translation(self):
        from tech_article_translator.models import TerminologyEntry

        mgr = TerminologyManager()
        mgr.add(
            TerminologyEntry(
                id="t1", source_term="cache line", target_term="缓存行"
            )
        )
        assert mgr.select_for_text("缓存行是内存传输的基本单位。") == []
        assert len(mgr.select_for_text("the cache line size")) == 1


class TestAnalysisOverlay:
    def test_analysis_terms_injected_below_user_entries(self):
        from tech_article_translator.models import ArticleAnalysis, TerminologyEntry
        from tech_article_translator.models.translation import TerminologySuggestion
        from tech_article_translator.translation.terminology_manager import (
            overlay_analysis_terms,
        )

        base = TerminologyManager()
        base.add(
            TerminologyEntry(id="u1", source_term="cache", target_term="用户缓存")
        )
        analysis = ArticleAnalysis(
            article_title="t",
            summary="s",
            terminology=[
                TerminologySuggestion(
                    source="cache", target="分析缓存", description=""
                ),  # 与用户表冲突 → 丢弃
                TerminologySuggestion(
                    source="cache line", target="缓存行", description="传输单位"
                ),  # 新术语 → 注入
            ],
        )

        overlay = overlay_analysis_terms(base, analysis)
        selected = overlay.select_for_text("cache and cache line")
        by_source = {e.source_term: e for e in selected}
        assert by_source["cache"].target_term == "用户缓存"  # 用户表优先
        assert by_source["cache line"].target_term == "缓存行"

    def test_no_analysis_no_change(self):
        from tech_article_translator.translation.terminology_manager import (
            overlay_analysis_terms,
        )

        base = TerminologyManager()
        overlay = overlay_analysis_terms(base, None)
        assert overlay.list_entries() == []
