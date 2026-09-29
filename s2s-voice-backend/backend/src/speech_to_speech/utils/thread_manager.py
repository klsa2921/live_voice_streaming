import logging
import threading
from collections.abc import Sequence
from typing import Any

logger = logging.getLogger(__name__)


class ThreadManager:
    """
    Manages multiple threads used to execute given handler tasks.
    """

    def __init__(self, handlers: Sequence[Any]) -> None:
        self.handlers = handlers
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        for handler in self.handlers:
            # Daemon threads so interpreter exit is never blocked by a handler
            # stuck inside a network call (LLM responses.create up to ~20s,
            # OmniVoice client.post up to ~60s) — stop_event is only checked
            # between items, so such a handler can't observe it mid-request.
            # stop()/wait() below still join cleanly on the normal path; daemon
            # status only matters as a backstop for a wedged network call.
            thread = threading.Thread(target=handler.run, name=type(handler).__name__, daemon=True)
            self.threads.append(thread)
            thread.start()

    def wait(self) -> None:
        for thread in self.threads:
            thread.join()

    def stop(self) -> None:
        # Signal all handlers to stop
        for handler in self.handlers:
            handler.stop_event.set()

        # Wait for all threads to finish with timeout
        for i, thread in enumerate(self.threads):
            if thread.is_alive():
                thread.join(timeout=5.0)
                if thread.is_alive():
                    logger.warning(f"Thread {i} ({thread.name}) did not terminate within timeout")
