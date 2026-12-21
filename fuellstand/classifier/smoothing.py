"""Glättung: Mehrheitsentscheid über die letzten N Rohergebnisse."""
from __future__ import annotations

import threading
from collections import Counter, deque


class Smoother:
    def __init__(self, window: int = 3, min_votes: int = 2, initial: str | None = None):
        self.window = max(1, int(window))
        self.min_votes = max(1, min(int(min_votes), self.window))
        self.history: deque[str] = deque(maxlen=self.window)
        self.stable: str | None = initial
        self._lock = threading.Lock()

    def configure(self, window: int, min_votes: int) -> None:
        with self._lock:
            window = max(1, int(window))
            if window != self.window:
                self.history = deque(list(self.history)[-window:], maxlen=window)
                self.window = window
            self.min_votes = max(1, min(int(min_votes), self.window))

    def update(self, raw_label: str) -> tuple[str, bool]:
        """Neues Rohlabel einspeisen. Rückgabe: (stabiles Label, hat sich geändert)."""
        with self._lock:
            self.history.append(raw_label)
            if self.stable is None:
                self.stable = raw_label
                return self.stable, True
            label, votes = Counter(self.history).most_common(1)[0]
            if label != self.stable and votes >= self.min_votes:
                self.stable = label
                return label, True
            return self.stable, False

    def reset(self, label: str | None = None) -> None:
        with self._lock:
            self.history.clear()
            self.stable = label
