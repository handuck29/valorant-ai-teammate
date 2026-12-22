"""Điều khiển máy tính có kiểm soát: chuột, bàn phím, mở app — chỉ khi được cho phép.

Mặc định TẮT. Quyền chỉ tồn tại trong RAM, tự tắt sau vài phút, và mọi thao tác
bị kiểm tra lại ở phía server trước khi gửi input thật.
"""

from vat.control.actions import PlanError, canonical_app, validate_actions, validate_action
from vat.control.permission import ControlDisabled, ControlPermission, PermissionSnapshot

__all__ = [
    "ControlDisabled",
    "ControlPermission",
    "PermissionSnapshot",
    "PlanError",
    "canonical_app",
    "validate_action",
    "validate_actions",
]
