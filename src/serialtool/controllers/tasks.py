import asyncio
import logging
from collections.abc import Coroutine
from typing import Any

from serialtool.core.models import SerialToolError

logger = logging.getLogger(__name__)


class Tasks:
    """Track in-flight operations until shutdown, routing errors to the owner."""

    def __init__(self, report):
        self.report = report
        self.pending = set()
        self.closing = False

    async def drain(self):
        if self.pending:
            await asyncio.gather(*tuple(self.pending), return_exceptions=True)

    def spawn(self, operation: Coroutine[Any, Any, None]) -> None:
        if self.closing:
            operation.close()
            return
        task = asyncio.create_task(self._execute(operation))
        self.pending.add(task)
        task.add_done_callback(self.done)

    async def _execute(self, operation: Coroutine[Any, Any, None]) -> None:
        try:
            await operation
        except (SerialToolError, OSError) as exc:
            self.report(str(exc))

    def done(self, task: asyncio.Task[None]) -> None:
        self.pending.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error(
                "Unhandled UI task error",
                exc_info=(type(error), error, error.__traceback__),
            )
            self.report(f"Internal error: {error}")
