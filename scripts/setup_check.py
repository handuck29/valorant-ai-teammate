#!/usr/bin/env python3
"""Wrapper để chạy `python scripts/setup_check.py` từ thư mục dự án.

Toàn bộ logic nằm ở `vat.setup_check` để bản .exe đóng gói cũng dùng được.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from vat.setup_check import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
