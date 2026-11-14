import asyncio
import os
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtCore import QObject, Signal  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from tech_article_translator.ui.workers.async_bridge import AsyncBridge  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


def pump_events(app, times=200):
    for _ in range(times):
        app.processEvents()
        time.sleep(0.005)


class Collector(QObject):
    finished = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.results = []
        self.errors = []

    def on_done(self, result):
        self.results.append(result)

    def on_error(self, error):
        self.errors.append(error)


def test_submit_runs_coroutine_and_returns_result(qapp):
    bridge = AsyncBridge()
    bridge.start()
    try:
        collector = Collector()

        async def work():
            await asyncio.sleep(0.01)
            return 41 + 1

        bridge.submit(work, collector.on_done, collector.on_error)
        pump_events(qapp)
        assert collector.results == [42]
        assert collector.errors == []
    finally:
        bridge.shutdown()


def test_submit_error_routes_to_on_error(qapp):
    bridge = AsyncBridge()
    bridge.start()
    try:
        collector = Collector()

        async def boom():
            raise RuntimeError("kaboom")

        bridge.submit(boom, collector.on_done, collector.on_error)
        pump_events(qapp)
        assert collector.results == []
        assert len(collector.errors) == 1
        assert "kaboom" in str(collector.errors[0])
    finally:
        bridge.shutdown()


def test_loop_runs_off_ui_thread(qapp):
    bridge = AsyncBridge()
    bridge.start()
    try:
        collector = Collector()
        seen_threads = []

        async def probe():
            seen_threads.append(threading.current_thread().name)

        bridge.submit(probe, collector.on_done, collector.on_error)
        pump_events(qapp)
        assert seen_threads and seen_threads[0] != threading.current_thread().name
    finally:
        bridge.shutdown()


def test_shutdown_then_submit_is_safe(qapp):
    bridge = AsyncBridge()
    bridge.start()
    bridge.shutdown()
    collector = Collector()

    async def work():
        return 1

    bridge.submit(work, collector.on_done, collector.on_error)  # must not raise
    pump_events(qapp, times=20)


def test_shutdown_terminates_promptly(qapp):
    bridge = AsyncBridge()
    bridge.start()

    async def forever():
        await asyncio.sleep(3600)

    bridge.submit(forever, None, None)
    pump_events(qapp, times=5)
    start = time.monotonic()
    bridge.shutdown()
    assert time.monotonic() - start < 2.5
