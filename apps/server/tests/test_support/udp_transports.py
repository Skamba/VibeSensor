"""Stand-ins for the ``asyncio.DatagramTransport`` a UDP protocol is handed."""

from __future__ import annotations


class DiscardTransport:
    """Accepts and drops every datagram (ACKs and commands nobody reads)."""

    def sendto(self, data: bytes, addr: tuple[str, int] | None = None) -> None:
        del data, addr

    def close(self) -> None:
        return None


class RecordingTransport:
    """Keeps every datagram sent, in order, for the test to inspect."""

    def __init__(self) -> None:
        self.sent: list[tuple[bytes, tuple[str, int]]] = []
        self.closed = False

    def sendto(self, data: bytes, addr: tuple[str, int]) -> None:
        self.sent.append((bytes(data), addr))

    def close(self) -> None:
        self.closed = True
