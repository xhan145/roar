"""Process-local ownership and recovery for the tray's dictation pipeline."""
from dataclasses import dataclass, field
from enum import Enum
from time import monotonic
from uuid import uuid4


class Delivery(Enum):
    SENT = "injected"
    NOT_SENT = "not inserted"
    UNCERTAIN = "insertion uncertain"


@dataclass(frozen=True)
class Destination:
    window: object
    control: object
    pid: int
    started: int
    exe: str
    title: str = field(default="", repr=False, compare=False)
    tab_title: str = field(default="", repr=False)


@dataclass(eq=False)
class Session:
    target: Destination | None
    began: float
    id: str = field(default_factory=lambda: uuid4().hex)
    phase: str = "listening"
    stopped: float = 0.0
    preview_at: float = 0.0
    preview_token: object = None

    def advance(self, expected, next_phase):
        """Called under the tray's state lock."""
        if self.phase != expected:
            return False
        self.phase = next_phase
        return True


@dataclass(frozen=True)
class Recovery:
    text: str = field(repr=False)
    outcome: Delivery
    expires: float


class RecoverySlot:
    """A single short-lived transcript, owned under the tray's state lock."""
    ttl = 120
    max_bytes = 400_000

    def __init__(self, clock=monotonic):
        self._clock = clock
        self.item = None

    def offer(self, text, outcome):
        if outcome is Delivery.SENT or not text or len(text) > self.max_bytes:
            return False
        if len(text.encode("utf-8", errors="replace")) > self.max_bytes:
            return False
        self.item = Recovery(text, outcome, self._clock() + self.ttl)
        return True

    def get(self):
        if self.item is not None and self._clock() >= self.item.expires:
            self.clear()
        return self.item

    def available(self):
        return self.item is not None and self._clock() < self.item.expires

    def clear(self):
        self.item = None
