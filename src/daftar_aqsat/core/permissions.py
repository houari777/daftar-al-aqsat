"""Role/permission matrix enforced inside the service layer.

The desktop UI always constructs services with the authenticated
:class:`Actor`.  A service constructed without an actor is trusted
internal/test code (anyone who can run code against the local database
file already owns the data); it is never how the UI operates.  Every
mutating or sensitive service method calls :func:`require`, so reaching
a screen without the permission is not enough to perform the action.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Mapping


class PermissionDenied(PermissionError):
    """Raised when the actor's role may not perform an operation."""


@dataclass(frozen=True)
class Actor:
    id: int | None
    username: str
    role: str

    @classmethod
    def from_user(cls, user: Mapping) -> "Actor":
        return cls(id=user.get("id"), username=str(user.get("username") or ""),
                   role=str(user.get("role") or ""))


# Trusted internal caller (tests, migrations, receipt rendering helpers).
SYSTEM_ACTOR = Actor(id=None, username="system", role="owner")

# Permission names are stable strings; the matrix below is the single
# documented source of truth for who may do what.
PERMISSIONS = {
    "dashboard.view", "customers.view", "customers.create", "customers.update",
    "customers.delete", "documents.manage", "salaries.manage",
    "products.view", "products.manage", "contracts.view", "contracts.create",
    "contracts.transition", "payments.view", "payments.collect",
    "suppliers.view", "suppliers.manage", "purchases.manage",
    "cashbox.view", "cashbox.operate", "expenses.create",
    "sales.create", "sales.return", "sales.discount_approve",
    "warranties.view", "warranties.manage", "reports.view",
    "reports.export", "finance.export", "settings.manage",
    "backup.create", "backup.restore", "users.manage", "audit.view",
    "reversals.create", "receipts.export",
    # Granular prompt-gap permissions (view/create/update/delete/print/export).
    "customers.print", "customers.export", "documents.view",
    "documents.print", "products.create", "products.update",
    "products.delete", "products.print", "stock.count",
    "contracts.update", "contracts.delete", "contracts.print",
    "payments.print", "suppliers.create", "suppliers.update",
    "suppliers.delete", "suppliers.print", "purchases.view",
    "purchases.create", "purchases.update", "purchases.delete",
    "purchase_returns.create", "sales.view", "sales.update",
    "sales.delete", "sales.print", "exchanges.create",
    "warranties.create", "warranties.update", "warranties.delete",
    "maintenance.view", "maintenance.create", "maintenance.update",
    "maintenance.delete", "maintenance.print", "reports.print",
    "imports.manage",
}

_MANAGER = {
    "dashboard.view", "customers.view", "customers.create", "customers.update",
    "documents.manage", "salaries.manage", "products.view", "products.manage",
    "contracts.view", "contracts.create", "contracts.transition",
    "payments.view", "payments.collect", "suppliers.view", "suppliers.manage",
    "purchases.manage", "cashbox.view", "cashbox.operate", "expenses.create",
    "sales.create", "sales.return", "sales.discount_approve",
    "warranties.view", "warranties.manage", "reports.view",
    "reversals.create", "receipts.export",
    # Granular prompt-gap permissions (view/create/update/delete/print/export).
    "customers.print", "customers.export", "documents.view",
    "documents.print", "products.create", "products.update",
    "products.delete", "products.print", "stock.count",
    "contracts.update", "contracts.delete", "contracts.print",
    "payments.print", "suppliers.create", "suppliers.update",
    "suppliers.delete", "suppliers.print", "purchases.view",
    "purchases.create", "purchases.update", "purchases.delete",
    "purchase_returns.create", "sales.view", "sales.update",
    "sales.delete", "sales.print", "exchanges.create",
    "warranties.create", "warranties.update", "warranties.delete",
    "maintenance.view", "maintenance.create", "maintenance.update",
    "maintenance.delete", "maintenance.print", "reports.print",
    "imports.manage",
}
_CASHIER = {
    "dashboard.view", "customers.view", "customers.create", "products.view",
    "contracts.view", "payments.view", "payments.collect", "cashbox.view",
    "cashbox.operate", "expenses.create", "sales.create", "sales.return",
    "warranties.view", "receipts.export", "customers.print",
    "contracts.print", "payments.print", "sales.view", "sales.print",
    "exchanges.create", "maintenance.view", "maintenance.create",
    "maintenance.print",
}
_VIEWER = {
    "dashboard.view", "customers.view", "products.view", "contracts.view",
    "payments.view", "suppliers.view", "purchases.view", "sales.view",
    "warranties.view", "maintenance.view", "reports.view",
}

ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    # Owner: everything, including backup/restore, sensitive settings,
    # financial/report export, user management and the audit log.
    "owner": frozenset(PERMISSIONS),
    # Manager: full shop operations and documented reversals, but no
    # backup/restore, sensitive settings, export, users or audit log.
    "manager": frozenset(_MANAGER),
    # Cashier: collect, sell, return, run the drawer.  No sensitive
    # documents/salaries, no price/stock editing, no contracts creation,
    # no purchasing, no discount approval, no export.
    "cashier": frozenset(_CASHIER),
    # Viewer: look only.  No mutation and no export.
    "viewer": frozenset(_VIEWER),
}

ROLE_LABELS = {
    "owner": "المالك",
    "manager": "مدير",
    "cashier": "أمين صندوق",
    "viewer": "مشاهدة فقط",
}


def can(actor: Actor | None, permission: str) -> bool:
    role = (actor or SYSTEM_ACTOR).role
    return permission in ROLE_PERMISSIONS.get(role, frozenset())


def require(actor: Actor | None, permission: str) -> Actor:
    """Return the effective actor or raise :class:`PermissionDenied`."""
    effective = actor or SYSTEM_ACTOR
    if permission not in ROLE_PERMISSIONS.get(effective.role, frozenset()):
        raise PermissionDenied(
            "ليست لديك الصلاحية لتنفيذ هذه العملية "
            f"({ROLE_LABELS.get(effective.role, effective.role)}).")
    return effective
