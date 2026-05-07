"""Authentication and role-based authorization primitives for ServeNova."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

ROLES = {"owner", "captain", "cashier", "kitchen_staff"}
ROLE_PERMISSIONS: dict[str, set[str]] = {
    "owner": {"*"},
    "captain": {
        "dashboard:read",
        "branch:read",
        "table:read",
        "table:update",
        "menu:read",
        "menu:write",
        "branch:update",
        "order:read",
        "order:create",
        "order:update_service",
        "order:modify",
        "order:hold",
        "order:cancel",
        "table:operate",
        "reservation:read",
        "reservation:write",
        "inventory:read",
        "procurement:read",
        "procurement:write",
        "crm:read",
        "crm:write",
        "reports:read",
        "settings:read",
        "settings:write",
    },
    "cashier": {
        "dashboard:read",
        "branch:read",
        "table:read",
        "menu:read",
        "order:read",
        "order:update_payment",
        "billing:write",
        "reservation:read",
        "crm:read",
        "crm:write",
        "reports:read",
    },
    "kitchen_staff": {
        "branch:read",
        "menu:read",
        "order:read",
        "order:update_kitchen",
        "kot:update",
        "inventory:read",
        "procurement:read",
    },
}

STATUS_PERMISSIONS = {
    "open": "order:update_service",
    "preparing": "order:update_kitchen",
    "ready": "order:update_kitchen",
    "served": "order:update_service",
    "paid": "order:update_payment",
    "cancelled": "order:update_service",
}


@dataclass(frozen=True)
class Principal:
    """Authenticated user context used for authorization decisions."""

    id: int
    company_id: int
    branch_id: int | None
    name: str
    email: str
    role: str
    token: str | None = None
    legacy: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "company_id": self.company_id,
            "branch_id": self.branch_id,
            "name": self.name,
            "email": self.email,
            "role": self.role,
            "legacy": self.legacy,
        }


def has_permission(role: str, permission: str) -> bool:
    permissions = ROLE_PERMISSIONS.get(role, set())
    return "*" in permissions or permission in permissions
