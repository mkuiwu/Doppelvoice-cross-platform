"""In-memory bilingual captions for the UI thread."""
from dataclasses import dataclass
from datetime import datetime
import time

from doppelvoice.engine.base import TranslationEvent


@dataclass(frozen=True)
class Caption:
    source: str = ''
    target: str = ''
    clock: str = ''
    elapsed: str = ''


class CaptionFeed:
    def __init__(self, limit=500) -> None:
        self._rows: dict[int, Caption] = {}
        self.limit = max(1, limit)
        self._next: dict[str, int] = {}
        self._live = self._shown = 0
        self._start = None
        self.offset = 0.
        self.version = 0
        self.begin()

    @property
    def current(self) -> tuple[str, str]:
        entry = self._rows.get(self._shown, Caption())
        return entry.source, entry.target

    @property
    def latest(self) -> tuple[str, str]:
        entry = self._rows.get(self._live, Caption())
        return entry.source, entry.target

    def history(self):
        """The bottom anchor followed by older entries, including any pending live line."""
        yield self._rows.get(self._shown, Caption())
        for key in sorted(self._rows, reverse=True):
            if key < self._shown:
                yield self._rows[key]

    @property
    def unread(self) -> int:
        return sum(key > self._shown for key in self._rows)

    @property
    def reviewing(self) -> bool:
        return self._shown != self._live or self.offset > 0

    def begin(self) -> None:
        if not self._rows:
            self._start = time.monotonic()
        if not self.reviewing and self._shown in self._rows:
            self.version += 1
        self._first = max(self._rows, default=-1) + 1
        if not self.reviewing:
            self._shown = self._first
        self._live = self._first
        self._next = {'source_text': self._live, 'target_text': self._live}

    def accept(self, event: TranslationEvent) -> None:
        # No shared sentence ID: advance each stream independently, even on
        # an empty end marker. A late translation fills its own earlier row.
        row = self._next.get(event.kind)
        if row is None:
            return
        if event.is_definite:
            self._next[event.kind] += 1
        text = (event.text or '').strip()
        if not text or row < self._first:
            return

        previous = self._rows.get(row)
        if previous is None:
            seconds = int(time.monotonic() - self._start)
            elapsed = f'{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}'
            previous = Caption(clock=datetime.now().strftime('%H:%M:%S'), elapsed=elapsed)
        # Qwen has already accumulated deltas; both engines send snapshots.
        new = Caption(text if event.kind == 'source_text' else previous.source,
                      text if event.kind == 'target_text' else previous.target,
                      previous.clock, previous.elapsed)
        if new == previous:
            return
        self._rows[row] = new
        if len(self._rows) > self.limit:
            oldest = min(self._rows)
            del self._rows[oldest]
            self._first = max(self._first, oldest + 1)
        if not self.reviewing:
            self._shown = max(self._live, row)
        elif self._shown not in self._rows:
            self._shown = min(self._rows)
            self.offset = 0.
        self._live = max(self._live, row)
        # Late translations and new rows during review also affect the list.
        self.version += 1

    def finish(self) -> None:
        self._next.clear()

    def clear(self) -> None:
        if self._rows:
            self.version += 1
        self._rows.clear()
        self.offset = 0.
        # Keep counting pending ends, but don't restore cleared rows on late events.
        self._first = self._live = self._shown = max(self._next.values(), default=0)

    def step(self, delta: int) -> bool:
        rows = sorted(self._rows.keys() | {self._live})
        index = max(0, min(len(rows) - 1, rows.index(self._shown) - delta))
        if rows[index] == self._shown:
            return False
        self._show(rows[index])
        return True

    def live(self) -> None:
        self._show(self._live)

    def _show(self, row: int) -> None:
        if self._shown != row or self.offset:
            self.offset = 0.
            self._shown = row
            self.version += 1
