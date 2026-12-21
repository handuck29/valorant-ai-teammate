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
        """Return the newest `n` samples; pad with silence when not enough yet."""
        n = int(n)
        if n <= 0:
            return np.zeros(0, dtype=np.float32)
        have = min(n, self._filled)
        out = np.zeros(n, dtype=np.float32)
        if have <= 0:
            return out
        start = (self._write - have) % self.capacity
        if start + have <= self.capacity:
            out[n - have :] = self._buf[start : start + have]
        else:
            first = self.capacity - start
            out[n - have : n - have + first] = self._buf[start:]
            out[n - have + first :] = self._buf[: have - first]
        return out

    def clear(self) -> None:
        self._buf[:] = 0.0
        self._write = 0
        self._filled = 0
