"""A Modbus server for the checks of the Data View, which reads and writes over Modbus.

The server is pyclickplc's ``ClickServer`` over an in-memory provider, on a port that the
system picks. A check that starts it cannot clash with another check, a simulation or a
runner CLICK on port 502.
"""

from __future__ import annotations

import asyncio
import threading
from typing import Any

from pyclickplc import ClickServer, MemoryDataProvider


class ModbusPlc:
    """A fake PLC that serves its memory over Modbus TCP on its own thread."""

    def __init__(self) -> None:
        self.provider = MemoryDataProvider()
        self.host = "127.0.0.1"
        self.port = 0
        self._loop = asyncio.new_event_loop()
        self._server = ClickServer(self.provider, host=self.host, port=0)
        self._thread = threading.Thread(target=self._run, daemon=True, name="user-check-plc")

    def _run(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def start(self) -> None:
        """Listen on a free port. ``port`` holds it afterwards."""
        self._thread.start()
        asyncio.run_coroutine_threadsafe(self._server.start(), self._loop).result(timeout=10)
        port: Any = self._server.bound_port
        assert port, "The Modbus server did not listen."
        self.port = int(port)

    def stop(self) -> None:
        """Close every connection and stop the thread."""
        try:
            asyncio.run_coroutine_threadsafe(self._server.stop(), self._loop).result(timeout=10)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=10)
            self._loop.close()

    def read(self, address: str) -> Any:
        """Return the value that the PLC holds at *address*."""
        return self.provider.read(address)
