"""Thông báo lỗi nạp thư viện: rõ nguyên nhân, không chỉ dẫn pip trong bản .exe.

Người dùng bản ``MayValorant.exe`` (nhất là ở quán net) không thể chạy
``pip install``. Mọi lỗi thiếu/nạp lỗi thư viện đi qua đây để:
- bản mã nguồn: nêu đúng module thiếu + lệnh cài;
- bản .exe: nói rõ thành phần đi kèm bị thiếu/lỗi, gợi ý tải lại .exe và
  chạy ``--check-libs`` thay vì hướng dẫn cài pip vô ích.
"""

from __future__ import annotations

from vat import paths


def missing_module_name(exc: BaseException) -> str:
    """Tên module bị thiếu nếu đây là ModuleNotFoundError, ngược lại rỗng."""
    if isinstance(exc, ModuleNotFoundError):
        return str(getattr(exc, "name", "") or "")
    return ""


def looks_like_missing_module(exc: BaseException) -> bool:
    """True khi lỗi import là do thiếu module (không phải thiếu DLL/hỏng cài đặt)."""
    if isinstance(exc, ModuleNotFoundError):
        return True
    return "No module named" in str(exc)


def describe_import_failure(
    component: str,
    exc: BaseException,
    *,
    purpose: str,
    install_hint: str = "",
    frozen_hint: str = "",
    frozen: bool | None = None,
) -> str:
    """Câu tiếng Việt giải thích vì sao không import/nạp được một thư viện."""
    detail = f"{type(exc).__name__}: {exc}"
    missing = missing_module_name(exc)
    missing_module = looks_like_missing_module(exc)
    is_frozen = paths.is_frozen() if frozen is None else bool(frozen)

    if is_frozen:
        if frozen_hint:
            base = frozen_hint
        elif missing_module:
            base = (
                f"Bản .exe thiếu thành phần {component or missing or 'cần thiết'} "
                f"({purpose})."
            )
        else:
            base = (
                f"Bản .exe không nạp được thành phần {component or 'cần thiết'} "
                f"({purpose}) — có thể thiếu DLL hệ thống hoặc bị antivirus chặn."
            )
        return (
            f"{base} Chi tiết: {detail}. "
            "Hãy tải lại MayValorant.exe bản mới nhất; nếu vẫn lỗi, chạy "
            "MayValorant.exe --check-libs trong cmd để xem chi tiết."
        )

    hint = install_hint or (f"pip install {missing}" if missing and missing_module else "")
    if missing_module:
        tail = f" Cài: {hint}." if hint else ""
        return (
            f"Thiếu thư viện {missing or component} ({purpose}).{tail} "
            f"Chi tiết: {detail}"
        )
    tail = f" Cài lại: {hint}." if hint else ""
    return (
        f"Không nạp được thư viện {component or missing} ({purpose}) dù đã cài: "
        f"{detail}.{tail}"
    )
