"""Background asyncio thread bridged to the Qt UI thread via signals.

The UI thread never blocks on IO: coroutines are submitted to a dedicated
event loop running in a QThread; results (or exceptions) are marshalled
back through a Qt signal, which is thread-safe across queued connections.
"""

import asyncio
import logging
import threading

from PySide6.QtCore import QObject, QThread, Signal

logger = logging.getLogger("tech_article_translator.ui.bridge")


class _LoopRunner(QObject):
    def __init__(self, ready: threading.Event):
        super().__init__()
        self.loop: asyncio.AbstractEventLoop | None = None
        self._ready = ready

    def run(self) -> None:
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self._ready.set()
        self.loop.run_forever()
        self.loop.close()


class AsyncBridge(QObject):
    finished = Signal(object)  # (ticket, result, error)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ready = threading.Event()
        self._thread = QThread()
        self._runner = _LoopRunner(self._ready)
        self._runner.moveToThread(self._thread)
        self._thread.started.connect(self._runner.run)
        self.finished.connect(self._dispatch)
        self._pending: dict[int, tuple] = {}
        self._counter = 0
        self._counter_lock = threading.Lock()
        self._running = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread.start()
        self._ready.wait(timeout=5.0)

    def submit(self, coro_factory, on_done=None, on_error=None) -> None:
        """Schedule coro_factory() on the background loop; exactly one of
        on_done/on_error runs later on the UI thread."""
        loop = self._runner.loop if self._running else None
        if loop is None or not loop.is_running():
            logger.warning("bridge not running, dropping submitted coroutine")
            return
        with self._counter_lock:
            self._counter += 1
            ticket = self._counter
        self._pending[ticket] = (on_done, on_error)

        def _emit(ticket=ticket):
            def _inner(result, error):
                self.finished.emit((ticket, result, error))
            return _inner

        async def wrapped():
            try:
                result = await coro_factory()
            except Exception as error:  # noqa: BLE001 — bridge boundary
                logger.exception("background task failed")
                _emit()(None, error)
            else:
                _emit()(result, None)

        loop.call_soon_threadsafe(lambda: asyncio.ensure_future(wrapped(), loop=loop))

    def _dispatch(self, payload) -> None:
        ticket, result, error = payload
        on_done, on_error = self._pending.pop(ticket, (None, None))
        if error is not None:
            if on_error is not None:
                on_error(error)
        elif on_done is not None:
            on_done(result)

    def shutdown(self) -> None:
        if not self._running:
            return
        self._running = False
        loop = self._runner.loop
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._graceful_stop)
        self._thread.quit()
        self._thread.wait(2000)

    @staticmethod
    def _graceful_stop() -> None:
        loop = asyncio.get_running_loop()
        for task in asyncio.all_tasks(loop):
            task.cancel()
        loop.stop()
