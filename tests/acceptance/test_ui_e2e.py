"""Spec 19.6 UI acceptance: real service + bridge + pages, offscreen.

Threading note: aiosqlite connections bind to the event loop that created
them, so ALL service calls here go through the single bridge loop — exactly
like the real app. Mixing asyncio.run with bridge calls on one Database
would deadlock.
"""

import asyncio
import os
import sqlite3
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.providers.mock_provider import MockProvider  # noqa: E402
from tech_article_translator.storage.database import Database  # noqa: E402
from tech_article_translator.ui.main_window import MainWindow  # noqa: E402
from tech_article_translator.ui.services import AppService  # noqa: E402
from tech_article_translator.ui.workers import AsyncBridge  # noqa: E402

TEXT = "# UI 验收\n\n" + "\n\n".join(
    f"Paragraph number {i} discussing caches, memory and scheduling." 
    for i in range(8)
) + "\n"


class SlowMockProvider(MockProvider):
    def __init__(self, delay=0.03):
        super().__init__()
        self.delay = delay

    async def translate(self, system, user):
        await asyncio.sleep(self.delay)
        return await super().translate(system, user)


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def pump(app, seconds=1.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


class Harness:
    def __init__(self, qapp, db_path):
        self.app = qapp
        self.bridge = AsyncBridge()
        self.bridge.start()
        self.service = AppService(Database(db_path))
        self.bridge.submit(self.service.ensure_schema, lambda _: None, lambda e: pytest.fail(str(e)))
        self.pump(2.0)
        self.window = MainWindow(self.service, self.bridge)

    def call(self, factory, timeout=8.0):
        box = {}
        done = threading.Event()

        def on_done(result):
            box["result"] = result
            done.set()

        def on_error(error):
            box["error"] = error
            done.set()

        self.bridge.submit(factory, on_done, on_error)
        deadline = time.monotonic() + timeout
        while not done.is_set() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        assert done.is_set(), "bridge call timed out"
        if "error" in box:
            raise box["error"]
        return box["result"]

    def pump(self, seconds=1.0):
        pump(self.app, seconds)

    def close(self):
        self.bridge.submit(self.service.close, lambda _: None, lambda e: None)
        self.pump(1.0)
        self.bridge.shutdown()
        self.window.deleteLater()


def test_full_flow_start_pause_resume_edit_export_restart(qapp, tmp_path):
    db_path = tmp_path / "ui.sqlite3"
    harness = Harness(qapp, db_path)
    try:
        # --- 新建翻译:慢 provider,首个 chunk 完成后暂停 ---
        cancel = asyncio.Event()
        progresses = []

        def on_progress(chunk, outcome):
            progresses.append(outcome.status.value)
            if len(progresses) >= 1:
                cancel.set()

        result = harness.call(
            lambda: harness.service.start_translation(
                TEXT, "UI 文章", None,
                provider=SlowMockProvider(), provider_name="mock", model_name="mock",
                cancel_event=cancel, progress_callback=on_progress,
                target_tokens=10,
            )
        )
        assert result.aborted_reason == "cancelled"

        conn = sqlite3.connect(db_path)
        completed_after_pause = conn.execute(
            "SELECT COUNT(*) FROM translation_chunks WHERE status='completed'"
        ).fetchone()[0]
        conn.close()
        assert completed_after_pause >= 1  # 需求 10.5:暂停不丢已完成成果

        # --- 恢复 ---
        articles = harness.call(harness.service.list_articles)
        article_id = articles[0].id
        result = harness.call(
            lambda: harness.service.resume_translation(
                article_id,
                provider=MockProvider(), provider_name="mock", model_name="mock",
                cancel_event=asyncio.Event(),
            )
        )
        assert result.aborted_reason is None
        assert result.failed_nodes == 0

        conn = sqlite3.connect(db_path)
        total = conn.execute("SELECT COUNT(*) FROM translation_chunks").fetchone()[0]
        completed = conn.execute(
            "SELECT COUNT(*) FROM translation_chunks WHERE status='completed'"
        ).fetchone()[0]
        task_status = conn.execute("SELECT status FROM translation_tasks").fetchone()[0]
        conn.close()
        assert total == completed and task_status == "completed"

        # --- 编辑:人工修改 ---
        rows = harness.call(lambda: harness.service.load_editor_rows(article_id))
        target = next(r for r in rows if r.node_type == "paragraph")
        harness.call(
            lambda: harness.service.save_manual_edit(article_id, target.node_id, "人工定稿。")
        )

        conn = sqlite3.connect(db_path)
        manual = conn.execute(
            "SELECT is_manually_edited, translated_content FROM document_nodes "
            "WHERE article_id=? AND id=?",
            (article_id, target.node_id),
        ).fetchone()
        history = conn.execute(
            "SELECT COUNT(*) FROM translation_history WHERE node_id=? AND source='manual'",
            (target.node_id,),
        ).fetchone()[0]
        conn.close()
        assert manual[0] == 1 and manual[1] == "人工定稿。\n"
        assert history >= 1

        # --- 单段重译 + 人工保护 ---
        other = [r for r in rows if r.node_type == "paragraph" and r.node_id != target.node_id][0]
        rerun = harness.call(
            lambda: harness.service.retranslate_node(
                article_id, other.node_id,
                provider=MockProvider(), provider_name="mock", model_name="mock",
            )
        )
        assert rerun.failed_nodes == 0
        with pytest.raises(ValueError, match="人工"):
            harness.call(
                lambda: harness.service.retranslate_node(
                    article_id, target.node_id,
                    provider=MockProvider(), provider_name="mock", model_name="mock",
                )
            )

        # --- 导出 ---
        out_dir = tmp_path / "out"
        export_result = harness.call(lambda: harness.service.export_article(article_id, out_dir))
        assert export_result.md_path is not None
        assert export_result.integrity == "ok"
        assert "人工定稿。" in export_result.md_path.read_text(encoding="utf-8")
    finally:
        harness.close()

    # --- 模拟重启:全新 service/bridge 读同一个库 ---
    harness2 = Harness(qapp, db_path)
    try:
        harness2.window.switch_to("home")
        home = harness2.window.stack.widget(harness2.window.page_index("home"))
        home._render(harness2.call(harness2.service.list_tasks))
        assert home.task_table.rowCount() >= 1

        harness2.window.switch_to("articles")
        articles_page = harness2.window.stack.widget(harness2.window.page_index("articles"))
        articles_page._render(
            harness2.call(harness2.service.list_articles_with_dirs)
        )
        assert articles_page.table.rowCount() == 1

        harness2.window.open_editor(article_id)
        editor = harness2.window._editor_page
        rows = harness2.call(lambda: harness2.service.load_editor_rows(article_id))
        editor._render(rows)
        manual_row = editor.row_widgets[target.node_id]
        assert "人工定稿。" in manual_row.translated_edit.toPlainText()
        assert not manual_row.retranslate_button.isEnabled()
    finally:
        harness2.close()


def test_gui_boots_and_quits(qtbot, tmp_path):
    from PySide6.QtCore import QTimer

    from tech_article_translator.main import build_arg_parser

    args = build_arg_parser().parse_args(["gui", "--db", str(tmp_path / "boot.sqlite3")])
    from tech_article_translator import main as cli_main

    QTimer.singleShot(1500, QApplication.instance().quit)
    code = cli_main.cmd_gui(args)
    assert code == 0
