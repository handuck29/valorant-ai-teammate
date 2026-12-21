"""Ring buffer for continuous audio capture."""

from __future__ import annotations

import numpy as np


class RingBuffer:
    """Fixed-size circular buffer over mono float32 samples."""

    def __init__(self, capacity: int) -> None:
        self.capacity = max(int(capacity), 1)
        self._buf = np.zeros(self.capacity, dtype=np.float32)
        self._write = 0
        self._filled = 0

    def push(self, x: np.ndarray) -> None:
        data = np.asarray(x, dtype=np.float32).ravel()
        if data.size == 0:
            return
        if data.size >= self.capacity:
            self._buf[:] = data[-self.capacity :]
            self._write = 0
            self._filled = self.capacity
            return

        end = self._write + data.size
        if end <= self.capacity:
            self._buf[self._write : end] = data
        else:
            first = self.capacity - self._write
            self._buf[self._write :] = data[:first]
            self._buf[: end - self.capacity] = data[first:]
        self._write = end % self.capacity
        self._filled = min(self.capacity, self._filled + data.size)

    def read_last(self, n: int) -> np.ndarray:
        n = min(int(n), self._filled)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        start = (self._write - n) % self.capacity
        if start + n <= self.capacity:
            return self._buf[start : start + n].copy()
        first = self.capacity - start
        return np.concatenate([self._buf[start:], self._buf[: n - first]])

    def clear(self) -> None:
        self._buf[:] = 0.0
        self._write = 0
        self._filled = 0
