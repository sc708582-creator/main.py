"""Business services for ServeNova APIs."""

from __future__ import annotations

import json
from decimal import Decimal, InvalidOperation
from typing import Any

from .auth import Principal, STATUS_PERMISSIONS, has_permission
from .db import Database
from .models import ORDER_STATUSES, TABLE_STATUSES, money, utc_now_iso

DEFAULT_COMPANY_ID = 1
DEFAULT_RESTAURANT_ID = 1
DEFAULT_BRANCH_ID = 1
TAX_RATE = Decimal("0.0825")
KOT_STATUSES = {"pending", "preparing", "ready", "served"}
PAYMENT_MODES = {"cash", "upi", "card"}


class ValidationError(ValueError):
    """Raised when client input fails validation."""


class NotFoundError(LookupError):
    """Raised when a requested resource does not exist."""


class PermissionDeniedError(PermissionError):
    """Raised when a principal does not have the required permission."""


class AuthenticationError(PermissionError):
    """Raised when a token cannot be authenticated."""


class ServeNovaService:
    """Application service layer that coordinates persistence, branch scope, and RBAC."""

    def __init__(self, database: Database) -> None:
        self.database = database

    def legacy_principal(self) -> Principal:
        return Principal(1, DEFAULT_COMPANY_ID, DEFAULT_BRANCH_ID, "Legacy Owner", "legacy@servenova.local", "owner", legacy=True)

    def authenticate_token(self, token: str | None) -> Principal:
        if not token:
            return self.legacy_principal()
        with self.database.connect() as connection:
            user = connection.execute(
                """
                SELECT users.*, branches.active AS branch_active
                FROM users
                LEFT JOIN branches ON branches.id = users.branch_id
                WHERE users.api_token = ? AND users.active = 1
                """,
                (token,),
            ).fetchone()
        if not user:
            raise AuthenticationError("invalid or inactive API token")
        if user["branch_id"] is not None and not user["branch_active"]:
            raise AuthenticationError("user branch is inactive")
        return Principal(user["id"], user["company_id"], user["branch_id"], user["name"], user["email"], user["role"], token=token)

    def login(self, payload: dict[str, Any]) -> dict[str, Any]:
        role = str(payload.get("role", "")).strip()
        if not role:
            raise ValidationError("role is required")
        with self.database.connect() as connection:
            user = connection.execute(
                "SELECT * FROM users WHERE role = ? AND active = 1 ORDER BY branch_id IS NULL DESC, id LIMIT 1",
                (role,),
            ).fetchone()
        if not user:
            raise NotFoundError("role not found")
        principal = self.authenticate_token(user["api_token"])
        return {"token": user["api_token"], "user": principal.to_dict()}

    def me(self, principal: Principal) -> dict[str, Any]:
        return principal.to_dict()

    def require(self, principal: Principal, permission: str) -> None:
        if not has_permission(principal.role, permission):
            raise PermissionDeniedError(f"{principal.role} cannot {permission}")

    def resolve_branch_id(self, principal: Principal, requested_branch_id: int | None = None) -> int:
        branch_id = requested_branch_id or principal.branch_id or DEFAULT_BRANCH_ID
        with self.database.connect() as connection:
            branch = connection.execute(
                "SELECT * FROM branches WHERE id = ? AND company_id = ? AND active = 1",
                (branch_id, principal.company_id),
            ).fetchone()
        if not branch:
            raise NotFoundError("branch not found")
        if principal.branch_id is not None and principal.branch_id != branch_id and principal.role != "owner":
            raise PermissionDeniedError("user cannot access another branch")
        return branch_id

    def health(self, principal: Principal | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        branch_id = self.resolve_branch_id(principal)
        with self.database.connect() as connection:
            restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (DEFAULT_RESTAURANT_ID,)).fetchone()
            company = connection.execute("SELECT * FROM companies WHERE id = ?", (principal.company_id,)).fetchone()
            branch = connection.execute("SELECT * FROM branches WHERE id = ?", (branch_id,)).fetchone()
        return {"status": "ok", "company": company, "restaurant": restaurant, "branch": branch, "timestamp": utc_now_iso()}


    def readiness(self) -> dict[str, Any]:
        with self.database.connect() as connection:
            checks = {
                "companies": connection.execute("SELECT COUNT(*) AS count FROM companies").fetchone()["count"],
                "branches": connection.execute("SELECT COUNT(*) AS count FROM branches WHERE active = 1").fetchone()["count"],
                "users": connection.execute("SELECT COUNT(*) AS count FROM users WHERE active = 1").fetchone()["count"],
            }
        ready = all(value > 0 for value in checks.values())
        return {"status": "ready" if ready else "not_ready", "checks": checks, "timestamp": utc_now_iso()}

    def list_companies(self, principal: Principal) -> list[dict[str, Any]]:
        self.require(principal, "branch:read")
        with self.database.connect() as connection:
            return connection.execute("SELECT * FROM companies WHERE id = ? ORDER BY name", (principal.company_id,)).fetchall()

    def list_branches(self, principal: Principal) -> list[dict[str, Any]]:
        self.require(principal, "branch:read")
        with self.database.connect() as connection:
            if principal.role == "owner":
                return connection.execute("SELECT * FROM branches WHERE company_id = ? ORDER BY name", (principal.company_id,)).fetchall()
            return connection.execute("SELECT * FROM branches WHERE id = ?", (principal.branch_id,)).fetchall()


    def update_branch(self, branch_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "branch:update")
        branch_id = self.resolve_branch_id(principal, branch_id)
        allowed = {"name", "address", "timezone", "active"}
        updates = {key: payload[key] for key in allowed if key in payload}
        if not updates:
            raise ValidationError("at least one branch field is required")
        assignments = ", ".join(f"{key} = ?" for key in updates)
        values = [1 if key == "active" and updates[key] else updates[key] for key in updates]
        with self.database.connect() as connection:
            connection.execute(f"UPDATE branches SET {assignments} WHERE id = ?", (*values, branch_id))
            return connection.execute("SELECT * FROM branches WHERE id = ?", (branch_id,)).fetchone()

    def dashboard(self, principal: Principal | None = None, branch_id: int | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        self.require(principal, "dashboard:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            branch = connection.execute("SELECT * FROM branches WHERE id = ?", (branch_id,)).fetchone()
            revenue = connection.execute(
                "SELECT COALESCE(SUM(CAST(total AS REAL)), 0) AS value FROM orders WHERE status = 'paid' AND branch_id = ?",
                (branch_id,),
            ).fetchone()["value"]
            open_orders = connection.execute(
                "SELECT COUNT(*) AS count FROM orders WHERE status NOT IN ('paid', 'cancelled') AND branch_id = ?",
                (branch_id,),
            ).fetchone()["count"]
            held_orders = connection.execute(
                "SELECT COUNT(*) AS count FROM orders WHERE hold_reason IS NOT NULL AND status NOT IN ('paid', 'cancelled') AND branch_id = ?",
                (branch_id,),
            ).fetchone()["count"]
            upcoming_reservations = connection.execute(
                "SELECT COUNT(*) AS count FROM reservations WHERE status = 'booked' AND branch_id = ?",
                (branch_id,),
            ).fetchone()["count"]
            low_stock = connection.execute(
                "SELECT COUNT(*) AS count FROM inventory_items WHERE quantity < par_level AND branch_id = ?",
                (branch_id,),
            ).fetchone()["count"]
            table_mix = connection.execute(
                "SELECT status, COUNT(*) AS count FROM dining_tables WHERE branch_id = ? GROUP BY status ORDER BY status",
                (branch_id,),
            ).fetchall()
            kot_mix = connection.execute(
                "SELECT kot_status AS status, COUNT(*) AS count FROM orders WHERE branch_id = ? GROUP BY kot_status ORDER BY kot_status",
                (branch_id,),
            ).fetchall()
            recent_orders = connection.execute(
                """
                SELECT id, guest_name, status, kot_status, total, created_at, branch_id
                FROM orders
                WHERE branch_id = ?
                ORDER BY datetime(created_at) DESC, id DESC
                LIMIT 5
                """,
                (branch_id,),
            ).fetchall()
        return {
            "branch": branch,
            "metrics": {
                "revenue_today": money(revenue),
                "open_orders": open_orders,
                "held_orders": held_orders,
                "upcoming_reservations": upcoming_reservations,
                "low_stock_items": low_stock,
            },
            "table_mix": table_mix,
            "kot_mix": kot_mix,
            "recent_orders": recent_orders,
        }

    def list_tables(self, principal: Principal | None = None, branch_id: int | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "table:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute("SELECT * FROM dining_tables WHERE branch_id = ? ORDER BY name", (branch_id,)).fetchall()

    def update_table(self, table_id: int, payload: dict[str, Any], principal: Principal | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        self.require(principal, "table:update")
        status = payload.get("status")
        if status not in TABLE_STATUSES:
            raise ValidationError(f"status must be one of {sorted(TABLE_STATUSES)}")
        with self.database.connect() as connection:
            existing = self._get_table_for_update(connection, table_id, principal)
            connection.execute("UPDATE dining_tables SET status = ? WHERE id = ?", (status, table_id))
            self._audit_table(connection, existing["branch_id"], principal, "table_status", {"table_id": table_id, "status": status})
            return connection.execute("SELECT * FROM dining_tables WHERE id = ?", (table_id,)).fetchone()

    def transfer_table(self, table_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "table:operate")
        target_table_id = self._positive_int(payload.get("target_table_id"), "target_table_id")
        with self.database.connect() as connection:
            source = self._get_table_for_update(connection, table_id, principal)
            target = self._get_table_for_update(connection, target_table_id, principal)
            if source["branch_id"] != target["branch_id"]:
                raise ValidationError("tables must be in the same branch")
            if target["status"] in {"reserved", "cleaning"}:
                raise ValidationError("target table is not available for transfer")
            active_orders = connection.execute(
                "SELECT id FROM orders WHERE table_id = ? AND status NOT IN ('paid', 'cancelled')", (table_id,)
            ).fetchall()
            for order in active_orders:
                connection.execute("UPDATE orders SET table_id = ?, updated_at = ? WHERE id = ?", (target_table_id, utc_now_iso(), order["id"]))
                self._audit_order(connection, order["id"], principal, "table_transfer", {"from_table_id": table_id, "to_table_id": target_table_id})
            connection.execute("UPDATE dining_tables SET status = 'available' WHERE id = ?", (table_id,))
            connection.execute("UPDATE dining_tables SET status = 'seated' WHERE id = ?", (target_table_id,))
        return {"transferred_orders": len(active_orders), "from_table_id": table_id, "to_table_id": target_table_id}

    def merge_tables(self, table_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "table:operate")
        source_table_ids = [self._positive_int(value, "source table id") for value in payload.get("source_table_ids", [])]
        if not source_table_ids:
            raise ValidationError("source_table_ids is required")
        moved = 0
        with self.database.connect() as connection:
            target = self._get_table_for_update(connection, table_id, principal)
            for source_id in source_table_ids:
                if source_id == table_id:
                    continue
                source = self._get_table_for_update(connection, source_id, principal)
                if source["branch_id"] != target["branch_id"]:
                    raise ValidationError("tables must be in the same branch")
                orders = connection.execute(
                    "SELECT id FROM orders WHERE table_id = ? AND status NOT IN ('paid', 'cancelled')", (source_id,)
                ).fetchall()
                for order in orders:
                    connection.execute("UPDATE orders SET table_id = ?, updated_at = ? WHERE id = ?", (table_id, utc_now_iso(), order["id"]))
                    self._audit_order(connection, order["id"], principal, "table_merge", {"from_table_id": source_id, "to_table_id": table_id})
                    moved += 1
                connection.execute("UPDATE dining_tables SET status = 'available' WHERE id = ?", (source_id,))
            connection.execute("UPDATE dining_tables SET status = 'seated' WHERE id = ?", (table_id,))
        return {"merged_orders": moved, "target_table_id": table_id, "source_table_ids": source_table_ids}

    def split_table(self, table_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "table:operate")
        target_table_id = self._positive_int(payload.get("target_table_id"), "target_table_id")
        order_id = self._positive_int(payload.get("order_id"), "order_id")
        order_item_ids = [self._positive_int(value, "order_item_id") for value in payload.get("order_item_ids", [])]
        if not order_item_ids:
            raise ValidationError("order_item_ids is required")
        with self.database.connect() as connection:
            source = self._get_table_for_update(connection, table_id, principal)
            target = self._get_table_for_update(connection, target_table_id, principal)
            order = connection.execute("SELECT * FROM orders WHERE id = ? AND table_id = ?", (order_id, table_id)).fetchone()
            if not order:
                raise NotFoundError("order not found for source table")
            if source["branch_id"] != target["branch_id"] or order["branch_id"] != source["branch_id"]:
                raise ValidationError("split must stay within the same branch")
            if target["status"] in {"reserved", "cleaning"}:
                raise ValidationError("target table is not available for split")
            now = utc_now_iso()
            cursor = connection.execute(
                """
                INSERT INTO orders (restaurant_id, branch_id, table_id, guest_name, status, kot_status, subtotal, tax, total, cgst, sgst, created_at, updated_at, created_by)
                VALUES (?, ?, ?, ?, 'open', 'pending', '0.00', '0.00', '0.00', '0.00', '0.00', ?, ?, ?)
                """,
                (DEFAULT_RESTAURANT_ID, order["branch_id"], target_table_id, f"{order['guest_name']} split", now, now, None if principal.legacy else principal.id),
            )
            new_order_id = cursor.lastrowid
            placeholders = ",".join("?" for _ in order_item_ids)
            rows = connection.execute(
                f"SELECT * FROM order_items WHERE order_id = ? AND id IN ({placeholders})", (order_id, *order_item_ids)
            ).fetchall()
            if len(rows) != len(order_item_ids):
                raise ValidationError("one or more order items do not belong to this order")
            for row in rows:
                connection.execute("UPDATE order_items SET order_id = ? WHERE id = ?", (new_order_id, row["id"]))
            self._recalculate_order_totals(connection, order_id, Decimal(order.get("discount_total") or "0"))
            self._recalculate_order_totals(connection, new_order_id, Decimal("0"))
            self._audit_order(connection, order_id, principal, "table_split_source", {"new_order_id": new_order_id, "items": order_item_ids})
            self._audit_order(connection, new_order_id, principal, "table_split_target", {"source_order_id": order_id, "items": order_item_ids})
            connection.execute("UPDATE dining_tables SET status = 'seated' WHERE id IN (?, ?)", (table_id, target_table_id))
        return {"source_order": self.get_order(order_id, principal), "new_order": self.get_order(new_order_id, principal)}

    def list_menu(self, principal: Principal | None = None, branch_id: int | None = None, category: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "menu:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        filters = ["branch_id = ?"]
        params: list[Any] = [branch_id]
        if category:
            filters.append("category = ?")
            params.append(category)
        if search:
            filters.append("LOWER(name) LIKE ?")
            params.append(f"%{search.lower()}%")
        with self.database.connect() as connection:
            rows = connection.execute(f"SELECT * FROM menu_items WHERE {' AND '.join(filters)} ORDER BY category, name", params).fetchall()
        return [{**row, "available": bool(row["available"]), "price": money(row["price"])} for row in rows]

    def list_menu_categories(self, principal: Principal | None = None, branch_id: int | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "menu:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT category, COUNT(*) AS items FROM menu_items WHERE branch_id = ? GROUP BY category ORDER BY category",
                (branch_id,),
            ).fetchall()


    def create_menu_item(self, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "menu:write")
        branch_id = self.resolve_branch_id(principal, self._optional_int(payload.get("branch_id")))
        name = str(payload.get("name", "")).strip()
        category = str(payload.get("category", "")).strip() or "Uncategorized"
        if not name:
            raise ValidationError("name is required")
        price = self._money_input(payload.get("price", "0"), "price")
        if price < 0:
            raise ValidationError("price cannot be negative")
        with self.database.connect() as connection:
            cursor = connection.execute(
                """
                INSERT INTO menu_items (restaurant_id, branch_id, name, category, price, available)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (DEFAULT_RESTAURANT_ID, branch_id, name, category, money(price), 1 if payload.get("available", True) else 0),
            )
            return connection.execute("SELECT * FROM menu_items WHERE id = ?", (cursor.lastrowid,)).fetchone()

    def update_menu_item(self, menu_item_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "menu:write")
        allowed = {"name", "category", "price", "available"}
        updates = {key: payload[key] for key in allowed if key in payload}
        if not updates:
            raise ValidationError("at least one menu field is required")
        with self.database.connect() as connection:
            item = connection.execute("SELECT * FROM menu_items WHERE id = ?", (menu_item_id,)).fetchone()
            if not item:
                raise NotFoundError("menu item not found")
            self.resolve_branch_id(principal, item["branch_id"])
            normalized = []
            for key, value in updates.items():
                if key == "price":
                    price = self._money_input(value, "price")
                    if price < 0:
                        raise ValidationError("price cannot be negative")
                    normalized.append(money(price))
                elif key == "available":
                    normalized.append(1 if value else 0)
                else:
                    normalized.append(str(value).strip())
            assignments = ", ".join(f"{key} = ?" for key in updates)
            connection.execute(f"UPDATE menu_items SET {assignments} WHERE id = ?", (*normalized, menu_item_id))
            row = connection.execute("SELECT * FROM menu_items WHERE id = ?", (menu_item_id,)).fetchone()
        return {**row, "available": bool(row["available"]), "price": money(row["price"])}

    def list_orders(self, principal: Principal | None = None, branch_id: int | None = None, status: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "order:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        filters = ["orders.branch_id = ?"]
        params: list[Any] = [branch_id]
        if status:
            if status not in ORDER_STATUSES:
                raise ValidationError(f"status must be one of {sorted(ORDER_STATUSES)}")
            filters.append("orders.status = ?")
            params.append(status)
        if search:
            filters.append("LOWER(orders.guest_name) LIKE ?")
            params.append(f"%{search.lower()}%")
        with self.database.connect() as connection:
            return connection.execute(
                f"""
                SELECT orders.*, branches.name AS branch_name, dining_tables.name AS table_name
                FROM orders
                JOIN branches ON branches.id = orders.branch_id
                LEFT JOIN dining_tables ON dining_tables.id = orders.table_id
                WHERE {' AND '.join(filters)}
                ORDER BY datetime(orders.created_at) DESC, orders.id DESC
                """,
                params,
            ).fetchall()

    def get_order(self, order_id: int, principal: Principal | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        self.require(principal, "order:read")
        with self.database.connect() as connection:
            order = connection.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
            if not order:
                raise NotFoundError("order not found")
            self.resolve_branch_id(principal, order["branch_id"])
            items = connection.execute("SELECT * FROM order_items WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()
            payments = connection.execute("SELECT * FROM order_payments WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()
            history = connection.execute("SELECT * FROM order_audit_log WHERE order_id = ? ORDER BY id", (order_id,)).fetchall()
        return {**order, "items": items, "payments": payments, "history": history}

    def create_order(self, payload: dict[str, Any], principal: Principal | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        self.require(principal, "order:create")
        guest_name = str(payload.get("guest_name", "")).strip()
        if not guest_name:
            raise ValidationError("guest_name is required")
        branch_id = self.resolve_branch_id(principal, self._optional_int(payload.get("branch_id")))
        customer_id = self._optional_int(payload.get("customer_id"), "customer_id")
        table_id = payload.get("table_id")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ValidationError("items must be a non-empty list")
        with self.database.connect() as connection:
            if table_id is not None:
                table = connection.execute("SELECT id, status FROM dining_tables WHERE id = ? AND branch_id = ?", (table_id, branch_id)).fetchone()
                if not table:
                    raise ValidationError("table_id does not exist in this branch")
                if table["status"] in {"reserved", "cleaning"}:
                    raise ValidationError("table is not available for a new order")
            if customer_id is not None:
                customer = connection.execute("SELECT id FROM customers WHERE id = ? AND company_id = ?", (customer_id, principal.company_id)).fetchone()
                if not customer:
                    raise ValidationError("customer_id does not exist for this company")
            normalized_items, subtotal = self._normalize_items(connection, branch_id, items)
            self._assert_stock_available(connection, branch_id, normalized_items)
            now = utc_now_iso()
            tax_parts = self._tax_breakdown(subtotal, Decimal("0"))
            cursor = connection.execute(
                """
                INSERT INTO orders (restaurant_id, branch_id, table_id, guest_name, status, kot_status, subtotal, tax, total, discount_total, cgst, sgst, customer_id, created_at, updated_at, created_by)
                VALUES (?, ?, ?, ?, 'open', 'pending', ?, ?, ?, '0.00', ?, ?, ?, ?, ?, ?)
                """,
                (DEFAULT_RESTAURANT_ID, branch_id, table_id, guest_name, money(subtotal), tax_parts["tax"], tax_parts["total"], tax_parts["cgst"], tax_parts["sgst"], customer_id, now, now, None if principal.legacy else principal.id),
            )
            order_id = cursor.lastrowid
            self._insert_order_items(connection, order_id, normalized_items)
            if table_id is not None:
                connection.execute("UPDATE dining_tables SET status = 'seated' WHERE id = ?", (table_id,))
            self._audit_order(connection, order_id, principal, "order_created", {"items": normalized_items})
        return self.get_order(order_id, principal)

    def update_order(self, order_id: int, payload: dict[str, Any], principal: Principal | None = None) -> dict[str, Any]:
        principal = principal or self.legacy_principal()
        status = payload.get("status")
        if status not in ORDER_STATUSES:
            raise ValidationError(f"status must be one of {sorted(ORDER_STATUSES)}")
        self.require(principal, STATUS_PERMISSIONS[status])
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"} and status != order["status"]:
                raise ValidationError("paid or cancelled orders cannot change status")
            connection.execute("UPDATE orders SET status = ?, updated_at = ? WHERE id = ?", (status, utc_now_iso(), order_id))
            if status == "paid":
                self._finalize_paid_order(connection, order, payload, principal)
            if status == "cancelled":
                if order.get("table_id"):
                    connection.execute("UPDATE dining_tables SET status = 'available' WHERE id = ?", (order["table_id"],))
                connection.execute("UPDATE orders SET hold_reason = NULL WHERE id = ?", (order_id,))
                self._audit_order(connection, order_id, principal, "order_cancelled", {"reason": payload.get("reason", "")})
            else:
                self._audit_order(connection, order_id, principal, "order_status", {"status": status})
        return self.get_order(order_id, principal)

    def update_kot(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        status = payload.get("kot_status")
        if status not in KOT_STATUSES:
            raise ValidationError(f"kot_status must be one of {sorted(KOT_STATUSES)}")
        self.require(principal, "kot:update")
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot change KOT status")
            connection.execute("UPDATE orders SET kot_status = ?, updated_at = ? WHERE id = ?", (status, utc_now_iso(), order_id))
            self._audit_order(connection, order_id, principal, "kot_status", {"kot_status": status})
        return self.get_order(order_id, principal)

    def hold_order(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "order:hold")
        reason = str(payload.get("reason", "Customer requested hold")).strip() or "Customer requested hold"
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot be held")
            connection.execute("UPDATE orders SET hold_reason = ?, updated_at = ? WHERE id = ?", (reason, utc_now_iso(), order_id))
            self._audit_order(connection, order_id, principal, "order_held", {"reason": reason})
        return self.get_order(order_id, principal)

    def resume_order(self, order_id: int, principal: Principal) -> dict[str, Any]:
        self.require(principal, "order:hold")
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot be resumed")
            connection.execute("UPDATE orders SET hold_reason = NULL, updated_at = ? WHERE id = ?", (utc_now_iso(), order_id))
            self._audit_order(connection, order_id, principal, "order_resumed", {})
        return self.get_order(order_id, principal)

    def cancel_order(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "order:cancel")
        return self.update_order(order_id, {"status": "cancelled", "reason": payload.get("reason", "")}, principal)

    def modify_order_items(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "order:modify")
        action = str(payload.get("action", "")).strip()
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot be modified")
            if action == "add":
                normalized, _ = self._normalize_items(connection, order["branch_id"], [payload])
                self._assert_stock_available(connection, order["branch_id"], self._current_items_plus(connection, order_id, normalized))
                self._insert_order_items(connection, order_id, normalized)
            elif action == "update":
                order_item_id = self._positive_int(payload.get("order_item_id"), "order_item_id")
                quantity = self._positive_int(payload.get("quantity"), "quantity")
                row = connection.execute("SELECT * FROM order_items WHERE id = ? AND order_id = ?", (order_item_id, order_id)).fetchone()
                if not row:
                    raise NotFoundError("order item not found")
                line_total = Decimal(row["unit_price"]) * quantity
                connection.execute("UPDATE order_items SET quantity = ?, line_total = ? WHERE id = ?", (quantity, money(line_total), order_item_id))
                self._assert_stock_available(connection, order["branch_id"], self._current_items_plus(connection, order_id, []))
            elif action == "remove":
                order_item_id = self._positive_int(payload.get("order_item_id"), "order_item_id")
                existing_count = connection.execute("SELECT COUNT(*) AS count FROM order_items WHERE order_id = ?", (order_id,)).fetchone()["count"]
                if existing_count <= 1:
                    raise ValidationError("orders must keep at least one item")
                deleted = connection.execute("DELETE FROM order_items WHERE id = ? AND order_id = ?", (order_item_id, order_id)).rowcount
                if deleted == 0:
                    raise NotFoundError("order item not found")
            else:
                raise ValidationError("action must be add, update, or remove")
            self._recalculate_order_totals(connection, order_id, Decimal(order.get("discount_total") or "0"))
            self._audit_order(connection, order_id, principal, "order_items_modified", payload)
        return self.get_order(order_id, principal)

    def apply_discount(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "billing:write")
        discount = self._money_input(payload.get("discount_total", "0"), "discount_total")
        if discount < 0:
            raise ValidationError("discount_total cannot be negative")
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot be discounted")
            self._recalculate_order_totals(connection, order_id, discount)
            self._audit_order(connection, order_id, principal, "discount_applied", {"discount_total": money(discount), "previous": order.get("discount_total")})
        return self.get_order(order_id, principal)

    def split_bill(self, order_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "billing:write")
        splits = payload.get("splits")
        if not isinstance(splits, list) or not splits:
            raise ValidationError("splits must be a non-empty list")
        with self.database.connect() as connection:
            order = self._get_order_for_update(connection, order_id, principal)
            if order["status"] in {"paid", "cancelled"}:
                raise ValidationError("paid or cancelled orders cannot be split")
            total = Decimal(order["total"])
            parsed = []
            paid = Decimal("0")
            for index, split in enumerate(splits, start=1):
                mode = split.get("payment_mode")
                if mode not in PAYMENT_MODES:
                    raise ValidationError(f"payment_mode must be one of {sorted(PAYMENT_MODES)}")
                amount = self._money_input(split.get("amount", "0"), "amount")
                if amount <= 0:
                    raise ValidationError("split amount must be greater than zero")
                paid += amount
                parsed.append((split.get("bill_name") or f"Bill {index}", mode, money(amount)))
            if money(paid) != money(total):
                raise ValidationError("split payments must equal order total")
            now = utc_now_iso()
            connection.execute("DELETE FROM order_payments WHERE order_id = ?", (order_id,))
            connection.executemany(
                "INSERT INTO order_payments (order_id, bill_name, payment_mode, amount, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                [(order_id, name, mode, amount, now, None if principal.legacy else principal.id) for name, mode, amount in parsed],
            )
            payment_mode = parsed[0][1] if len({mode for _, mode, _ in parsed}) == 1 else None
            connection.execute("UPDATE orders SET payment_mode = ?, updated_at = ? WHERE id = ?", (payment_mode, now, order_id))
            self._audit_order(connection, order_id, principal, "bill_split", {"splits": parsed})
        return self.get_order(order_id, principal)


    def list_vendors(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "procurement:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute(
                "SELECT * FROM vendors WHERE branch_id = ? AND active = 1 ORDER BY name", (branch_id,)
            ).fetchall()

    def create_purchase_order(self, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "procurement:write")
        branch_id = self.resolve_branch_id(principal, self._optional_int(payload.get("branch_id")))
        vendor_id = self._positive_int(payload.get("vendor_id"), "vendor_id")
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ValidationError("items must be a non-empty list")
        with self.database.connect() as connection:
            vendor = connection.execute("SELECT * FROM vendors WHERE id = ? AND branch_id = ? AND active = 1", (vendor_id, branch_id)).fetchone()
            if not vendor:
                raise ValidationError("vendor_id does not exist for this branch")
            normalized: list[dict[str, Any]] = []
            subtotal = Decimal("0")
            for item in items:
                inventory_item_id = self._positive_int(item.get("inventory_item_id"), "inventory_item_id")
                quantity = self._decimal_input(item.get("quantity", "0"), "quantity")
                unit_cost = self._money_input(item.get("unit_cost", "0"), "unit_cost")
                if quantity <= 0 or unit_cost < 0:
                    raise ValidationError("purchase quantities must be positive and costs cannot be negative")
                inventory = connection.execute("SELECT * FROM inventory_items WHERE id = ? AND branch_id = ?", (inventory_item_id, branch_id)).fetchone()
                if not inventory:
                    raise ValidationError("inventory_item_id does not exist for this branch")
                line_total = quantity * unit_cost
                subtotal += line_total
                normalized.append({"inventory_item_id": inventory_item_id, "quantity": float(quantity), "unit_cost": money(unit_cost), "line_total": money(line_total)})
            now = utc_now_iso()
            cursor = connection.execute(
                """
                INSERT INTO purchase_orders (company_id, branch_id, vendor_id, status, subtotal, expected_at, created_at, updated_at, created_by)
                VALUES (?, ?, ?, 'ordered', ?, ?, ?, ?, ?)
                """,
                (principal.company_id, branch_id, vendor_id, money(subtotal), payload.get("expected_at"), now, now, None if principal.legacy else principal.id),
            )
            purchase_order_id = cursor.lastrowid
            connection.executemany(
                """
                INSERT INTO purchase_order_items (purchase_order_id, inventory_item_id, quantity, unit_cost, line_total)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(purchase_order_id, item["inventory_item_id"], item["quantity"], item["unit_cost"], item["line_total"]) for item in normalized],
            )
        return self.get_purchase_order(purchase_order_id, principal)

    def list_purchase_orders(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "procurement:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT purchase_orders.*, vendors.name AS vendor_name
                FROM purchase_orders
                JOIN vendors ON vendors.id = purchase_orders.vendor_id
                WHERE purchase_orders.branch_id = ?
                ORDER BY datetime(purchase_orders.created_at) DESC, purchase_orders.id DESC
                """,
                (branch_id,),
            ).fetchall()

    def get_purchase_order(self, purchase_order_id: int, principal: Principal) -> dict[str, Any]:
        self.require(principal, "procurement:read")
        with self.database.connect() as connection:
            order = connection.execute(
                """
                SELECT purchase_orders.*, vendors.name AS vendor_name
                FROM purchase_orders
                JOIN vendors ON vendors.id = purchase_orders.vendor_id
                WHERE purchase_orders.id = ?
                """,
                (purchase_order_id,),
            ).fetchone()
            if not order:
                raise NotFoundError("purchase order not found")
            self.resolve_branch_id(principal, order["branch_id"])
            items = connection.execute(
                """
                SELECT purchase_order_items.*, inventory_items.name AS inventory_name, inventory_items.unit
                FROM purchase_order_items
                JOIN inventory_items ON inventory_items.id = purchase_order_items.inventory_item_id
                WHERE purchase_order_id = ?
                ORDER BY purchase_order_items.id
                """,
                (purchase_order_id,),
            ).fetchall()
        return {**order, "items": items}

    def receive_purchase_order(self, purchase_order_id: int, principal: Principal) -> dict[str, Any]:
        self.require(principal, "procurement:write")
        with self.database.connect() as connection:
            order = connection.execute("SELECT * FROM purchase_orders WHERE id = ?", (purchase_order_id,)).fetchone()
            if not order:
                raise NotFoundError("purchase order not found")
            self.resolve_branch_id(principal, order["branch_id"])
            if order["status"] == "received":
                return self.get_purchase_order(purchase_order_id, principal)
            if order["status"] == "cancelled":
                raise ValidationError("cancelled purchase orders cannot be received")
            items = connection.execute("SELECT * FROM purchase_order_items WHERE purchase_order_id = ?", (purchase_order_id,)).fetchall()
            for item in items:
                connection.execute(
                    "UPDATE inventory_items SET quantity = quantity + ?, cost_per_unit = ? WHERE id = ? AND branch_id = ?",
                    (item["quantity"], item["unit_cost"], item["inventory_item_id"], order["branch_id"]),
                )
            connection.execute("UPDATE purchase_orders SET status = 'received', updated_at = ? WHERE id = ?", (utc_now_iso(), purchase_order_id))
        return self.get_purchase_order(purchase_order_id, principal)

    def list_customers(self, principal: Principal, branch_id: int | None = None, search: str | None = None) -> list[dict[str, Any]]:
        self.require(principal, "crm:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        filters = ["company_id = ?", "(branch_id = ? OR branch_id IS NULL)"]
        params: list[Any] = [principal.company_id, branch_id]
        if search:
            filters.append("(LOWER(name) LIKE ? OR phone LIKE ? OR LOWER(email) LIKE ?)")
            needle = f"%{search.lower()}%"
            params.extend([needle, f"%{search}%", needle])
        with self.database.connect() as connection:
            return connection.execute(
                f"SELECT * FROM customers WHERE {' AND '.join(filters)} ORDER BY name",
                params,
            ).fetchall()

    def create_customer(self, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "crm:write")
        branch_id = self.resolve_branch_id(principal, self._optional_int(payload.get("branch_id")))
        name = str(payload.get("name", "")).strip()
        phone = str(payload.get("phone", "")).strip()
        if not name or not phone:
            raise ValidationError("name and phone are required")
        now = utc_now_iso()
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO customers (company_id, branch_id, name, phone, email, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(company_id, phone) DO UPDATE SET name = excluded.name, email = excluded.email, updated_at = excluded.updated_at
                """,
                (principal.company_id, branch_id, name, phone, str(payload.get("email", "")).strip(), now, now),
            )
            return connection.execute("SELECT * FROM customers WHERE company_id = ? AND phone = ?", (principal.company_id, phone)).fetchone()

    def recipe_profitability(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            menu_items = connection.execute("SELECT * FROM menu_items WHERE branch_id = ? ORDER BY category, name", (branch_id,)).fetchall()
            results = []
            for item in menu_items:
                cost_rows = connection.execute(
                    """
                    SELECT menu_item_ingredients.quantity_required, inventory_items.cost_per_unit
                    FROM menu_item_ingredients
                    JOIN inventory_items ON inventory_items.id = menu_item_ingredients.inventory_item_id
                    WHERE menu_item_ingredients.menu_item_id = ?
                    """,
                    (item["id"],),
                ).fetchall()
                recipe_cost = sum(Decimal(str(row["quantity_required"])) * Decimal(row["cost_per_unit"]) for row in cost_rows)
                price = Decimal(item["price"])
                margin = price - recipe_cost
                margin_percent = Decimal("0") if price == 0 else (margin / price) * Decimal("100")
                results.append({**item, "available": bool(item["available"]), "recipe_cost": money(recipe_cost), "gross_margin": money(margin), "gross_margin_percent": money(margin_percent)})
        return results

    def owner_report(self, principal: Principal, branch_id: int | None = None) -> dict[str, Any]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            revenue = connection.execute("SELECT COALESCE(SUM(CAST(total AS REAL)), 0) AS value FROM orders WHERE branch_id = ? AND status = 'paid'", (branch_id,)).fetchone()["value"]
            discounts = connection.execute("SELECT COALESCE(SUM(CAST(discount_total AS REAL)), 0) AS value FROM orders WHERE branch_id = ?", (branch_id,)).fetchone()["value"]
            payments = connection.execute("SELECT order_payments.payment_mode, COALESCE(SUM(CAST(order_payments.amount AS REAL)), 0) AS total FROM order_payments JOIN orders ON orders.id = order_payments.order_id WHERE orders.branch_id = ? GROUP BY order_payments.payment_mode", (branch_id,)).fetchall()
            top_items = connection.execute(
                """
                SELECT order_items.item_name, SUM(order_items.quantity) AS quantity, SUM(CAST(order_items.line_total AS REAL)) AS sales
                FROM order_items
                JOIN orders ON orders.id = order_items.order_id
                WHERE orders.branch_id = ?
                GROUP BY order_items.item_name
                ORDER BY quantity DESC
                LIMIT 5
                """,
                (branch_id,),
            ).fetchall()
            inventory_value = connection.execute("SELECT COALESCE(SUM(quantity * CAST(cost_per_unit AS REAL)), 0) AS value FROM inventory_items WHERE branch_id = ?", (branch_id,)).fetchone()["value"]
            customers = connection.execute("SELECT COUNT(*) AS count FROM customers WHERE company_id = ? AND (branch_id = ? OR branch_id IS NULL)", (principal.company_id, branch_id)).fetchone()["count"]
        return {"revenue": money(revenue), "discounts": money(discounts), "payments": payments, "top_items": top_items, "inventory_value": money(inventory_value), "customers": customers, "profitability": self.recipe_profitability(principal, branch_id)}


    def sales_report(self, principal: Principal, period: str = "daily", branch_id: int | None = None) -> dict[str, Any]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        formats = {"daily": "%Y-%m-%d", "monthly": "%Y-%m", "yearly": "%Y"}
        if period not in formats:
            raise ValidationError("period must be daily, monthly, or yearly")
        bucket = formats[period]
        with self.database.connect() as connection:
            rows = connection.execute(
                f"""
                SELECT strftime('{bucket}', created_at) AS period,
                       COUNT(*) AS orders,
                       COALESCE(SUM(CAST(subtotal AS REAL)), 0) AS subtotal,
                       COALESCE(SUM(CAST(discount_total AS REAL)), 0) AS discounts,
                       COALESCE(SUM(CAST(cgst AS REAL)), 0) AS cgst,
                       COALESCE(SUM(CAST(sgst AS REAL)), 0) AS sgst,
                       COALESCE(SUM(CAST(total AS REAL)), 0) AS total
                FROM orders
                WHERE branch_id = ? AND status = 'paid'
                GROUP BY strftime('{bucket}', created_at)
                ORDER BY period DESC
                """,
                (branch_id,),
            ).fetchall()
        return {"period": period, "branch_id": branch_id, "rows": [self._money_row(row, {"subtotal", "discounts", "cgst", "sgst", "total"}) for row in rows]}

    def peak_hours_report(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT strftime('%H', created_at) AS hour, COUNT(*) AS orders, COALESCE(SUM(CAST(total AS REAL)), 0) AS total
                FROM orders
                WHERE branch_id = ?
                GROUP BY strftime('%H', created_at)
                ORDER BY orders DESC, hour
                """,
                (branch_id,),
            ).fetchall()
        return [self._money_row(row, {"total"}) for row in rows]

    def item_sales_report(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        profitability = {item["id"]: item for item in self.recipe_profitability(principal, branch_id)}
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT order_items.menu_item_id, order_items.item_name, SUM(order_items.quantity) AS quantity,
                       COALESCE(SUM(CAST(order_items.line_total AS REAL)), 0) AS sales
                FROM order_items
                JOIN orders ON orders.id = order_items.order_id
                WHERE orders.branch_id = ?
                GROUP BY order_items.menu_item_id, order_items.item_name
                ORDER BY quantity DESC
                """,
                (branch_id,),
            ).fetchall()
        result = []
        for row in rows:
            item_profit = profitability.get(row["menu_item_id"], {})
            recipe_cost = Decimal(item_profit.get("recipe_cost", "0")) * Decimal(str(row["quantity"] or 0))
            gross_profit = Decimal(str(row["sales"] or 0)) - recipe_cost
            result.append({**self._money_row(row, {"sales"}), "recipe_cost_total": money(recipe_cost), "gross_profit": money(gross_profit)})
        return result

    def staff_productivity_report(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT users.id AS staff_id, users.name, users.role, COUNT(orders.id) AS orders,
                       COALESCE(SUM(CAST(orders.total AS REAL)), 0) AS sales
                FROM users
                LEFT JOIN orders ON orders.created_by = users.id AND orders.branch_id = ?
                WHERE users.company_id = ? AND (users.branch_id = ? OR users.branch_id IS NULL)
                GROUP BY users.id, users.name, users.role
                ORDER BY sales DESC, orders DESC
                """,
                (branch_id, principal.company_id, branch_id),
            ).fetchall()
        return [self._money_row(row, {"sales"}) for row in rows]

    def tax_report(self, principal: Principal, branch_id: int | None = None) -> dict[str, Any]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            row = connection.execute(
                """
                SELECT COALESCE(SUM(CAST(subtotal AS REAL)), 0) AS subtotal,
                       COALESCE(SUM(CAST(discount_total AS REAL)), 0) AS discounts,
                       COALESCE(SUM(CAST(cgst AS REAL)), 0) AS cgst,
                       COALESCE(SUM(CAST(sgst AS REAL)), 0) AS sgst,
                       COALESCE(SUM(CAST(tax AS REAL)), 0) AS tax,
                       COALESCE(SUM(CAST(total AS REAL)), 0) AS total
                FROM orders
                WHERE branch_id = ? AND status = 'paid'
                """,
                (branch_id,),
            ).fetchone()
        return self._money_row(row, {"subtotal", "discounts", "cgst", "sgst", "tax", "total"})

    def branch_comparison_report(self, principal: Principal) -> list[dict[str, Any]]:
        self.require(principal, "reports:read")
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT branches.id AS branch_id, branches.name AS branch_name,
                       (SELECT COUNT(*) FROM orders WHERE orders.branch_id = branches.id) AS orders,
                       (SELECT COALESCE(SUM(CAST(total AS REAL)), 0) FROM orders WHERE orders.branch_id = branches.id AND status = 'paid') AS revenue,
                       (SELECT COUNT(*) FROM inventory_items WHERE inventory_items.branch_id = branches.id AND quantity < par_level) AS low_stock_items
                FROM branches
                WHERE branches.company_id = ?
                ORDER BY revenue DESC
                """,
                (principal.company_id,),
            ).fetchall()
        return [self._money_row(row, {"revenue"}) for row in rows]

    def customer_insights(self, principal: Principal, branch_id: int | None = None) -> dict[str, Any]:
        self.require(principal, "crm:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            repeat = connection.execute(
                "SELECT COUNT(*) AS count FROM customers WHERE company_id = ? AND (branch_id = ? OR branch_id IS NULL) AND visits > 1",
                (principal.company_id, branch_id),
            ).fetchone()["count"]
            total = connection.execute(
                "SELECT COUNT(*) AS count FROM customers WHERE company_id = ? AND (branch_id = ? OR branch_id IS NULL)",
                (principal.company_id, branch_id),
            ).fetchone()["count"]
            top = connection.execute(
                """
                SELECT * FROM customers
                WHERE company_id = ? AND (branch_id = ? OR branch_id IS NULL)
                ORDER BY CAST(total_spend AS REAL) DESC, visits DESC
                LIMIT 5
                """,
                (principal.company_id, branch_id),
            ).fetchall()
        rate = Decimal("0") if total == 0 else Decimal(repeat) / Decimal(total) * Decimal("100")
        return {"customers": total, "repeat_customers": repeat, "repeat_rate": money(rate), "top_customers": top}

    def list_audit_log(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "order:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute(
                """
                SELECT order_audit_log.*, orders.branch_id, orders.guest_name, users.name AS actor_name
                FROM order_audit_log
                JOIN orders ON orders.id = order_audit_log.order_id
                LEFT JOIN users ON users.id = order_audit_log.actor_id
                WHERE orders.branch_id = ?
                ORDER BY order_audit_log.id DESC
                LIMIT 100
                """,
                (branch_id,),
            ).fetchall()


    def get_invoice(self, order_id: int, principal: Principal) -> dict[str, Any]:
        order = self.get_order(order_id, principal)
        with self.database.connect() as connection:
            branch = connection.execute("SELECT * FROM branches WHERE id = ?", (order["branch_id"],)).fetchone()
            restaurant = connection.execute("SELECT * FROM restaurants WHERE id = ?", (order["restaurant_id"],)).fetchone()
            customer = None
            if order.get("customer_id"):
                customer = connection.execute("SELECT * FROM customers WHERE id = ?", (order["customer_id"],)).fetchone()
            footer = connection.execute(
                """
                SELECT value FROM app_settings
                WHERE company_id = ? AND key = 'receipt.footer' AND (branch_id = ? OR branch_id IS NULL)
                ORDER BY branch_id IS NULL
                LIMIT 1
                """,
                (principal.company_id, order["branch_id"]),
            ).fetchone()
        paid = sum(Decimal(payment["amount"]) for payment in order["payments"])
        balance_due = Decimal(order["total"]) - paid
        return {
            "invoice_number": f"SN-{order['branch_id']:02d}-{order['id']:06d}",
            "issued_at": utc_now_iso(),
            "restaurant": restaurant,
            "branch": branch,
            "customer": customer,
            "order": order,
            "tax_breakdown": {"cgst": order["cgst"], "sgst": order["sgst"], "tax": order["tax"]},
            "paid": money(paid),
            "balance_due": money(balance_due),
            "receipt_footer": footer["value"] if footer else "Thank you for dining with ServeNova",
        }

    def payment_reconciliation(self, principal: Principal, branch_id: int | None = None) -> dict[str, Any]:
        self.require(principal, "reports:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            rows = connection.execute(
                """
                SELECT orders.id AS order_id, orders.guest_name, orders.total, orders.status,
                       COALESCE(SUM(CAST(order_payments.amount AS REAL)), 0) AS paid
                FROM orders
                LEFT JOIN order_payments ON order_payments.order_id = orders.id
                WHERE orders.branch_id = ? AND orders.status = 'paid'
                GROUP BY orders.id, orders.guest_name, orders.total, orders.status
                ORDER BY orders.id DESC
                """,
                (branch_id,),
            ).fetchall()
        exceptions = []
        total_sales = Decimal("0")
        total_payments = Decimal("0")
        for row in rows:
            sale = Decimal(row["total"])
            paid = Decimal(str(row["paid"]))
            total_sales += sale
            total_payments += paid
            if money(sale) != money(paid):
                exceptions.append({**row, "total": money(sale), "paid": money(paid), "variance": money(paid - sale)})
        return {"branch_id": branch_id, "total_sales": money(total_sales), "total_payments": money(total_payments), "variance": money(total_payments - total_sales), "exceptions": exceptions}

    def list_settings(self, principal: Principal, branch_id: int | None = None) -> list[dict[str, Any]]:
        self.require(principal, "settings:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            return connection.execute("SELECT * FROM app_settings WHERE company_id = ? AND (branch_id = ? OR branch_id IS NULL) ORDER BY key", (principal.company_id, branch_id)).fetchall()

    def update_setting(self, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "settings:write")
        branch_id = self._optional_int(payload.get("branch_id"))
        if branch_id is not None:
            branch_id = self.resolve_branch_id(principal, branch_id)
        key = str(payload.get("key", "")).strip()
        value = str(payload.get("value", "")).strip()
        if not key:
            raise ValidationError("key is required")
        now = utc_now_iso()
        with self.database.connect() as connection:
            connection.execute(
                """
                INSERT INTO app_settings (company_id, branch_id, key, value, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(company_id, branch_id, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (principal.company_id, branch_id, key, value, now),
            )
            return connection.execute("SELECT * FROM app_settings WHERE company_id = ? AND key = ? AND (branch_id IS ? OR branch_id = ?)", (principal.company_id, key, branch_id, branch_id)).fetchone()

    def list_reservations(self, principal: Principal | None = None, branch_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "reservation:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        filters = ["reservations.branch_id = ?"]
        params: list[Any] = [branch_id]
        if status:
            if status not in {"booked", "seated", "cancelled", "completed"}:
                raise ValidationError("invalid reservation status")
            filters.append("reservations.status = ?")
            params.append(status)
        with self.database.connect() as connection:
            return connection.execute(
                f"""
                SELECT reservations.*, dining_tables.name AS table_name, branches.name AS branch_name
                FROM reservations
                JOIN branches ON branches.id = reservations.branch_id
                LEFT JOIN dining_tables ON dining_tables.id = reservations.table_id
                WHERE {' AND '.join(filters)}
                ORDER BY starts_at
                """,
                params,
            ).fetchall()


    def create_reservation(self, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "reservation:write")
        branch_id = self.resolve_branch_id(principal, self._optional_int(payload.get("branch_id")))
        guest_name = str(payload.get("guest_name", "")).strip()
        starts_at = str(payload.get("starts_at", "")).strip()
        party_size = self._positive_int(payload.get("party_size"), "party_size")
        table_id = self._optional_int(payload.get("table_id"), "table_id")
        if not guest_name or not starts_at:
            raise ValidationError("guest_name and starts_at are required")
        with self.database.connect() as connection:
            if table_id is not None:
                table = connection.execute("SELECT * FROM dining_tables WHERE id = ? AND branch_id = ?", (table_id, branch_id)).fetchone()
                if not table:
                    raise ValidationError("table_id does not exist in this branch")
                if table["status"] not in {"available", "reserved"}:
                    raise ValidationError("table is not available for reservation")
                connection.execute("UPDATE dining_tables SET status = 'reserved' WHERE id = ?", (table_id,))
            cursor = connection.execute(
                """
                INSERT INTO reservations (restaurant_id, branch_id, table_id, guest_name, party_size, starts_at, status)
                VALUES (?, ?, ?, ?, ?, ?, 'booked')
                """,
                (DEFAULT_RESTAURANT_ID, branch_id, table_id, guest_name, party_size, starts_at),
            )
            return connection.execute("SELECT * FROM reservations WHERE id = ?", (cursor.lastrowid,)).fetchone()

    def update_reservation(self, reservation_id: int, payload: dict[str, Any], principal: Principal) -> dict[str, Any]:
        self.require(principal, "reservation:write")
        allowed_statuses = {"booked", "seated", "cancelled", "completed"}
        with self.database.connect() as connection:
            reservation = connection.execute("SELECT * FROM reservations WHERE id = ?", (reservation_id,)).fetchone()
            if not reservation:
                raise NotFoundError("reservation not found")
            self.resolve_branch_id(principal, reservation["branch_id"])
            status = payload.get("status", reservation["status"])
            if status not in allowed_statuses:
                raise ValidationError(f"status must be one of {sorted(allowed_statuses)}")
            table_id = self._optional_int(payload.get("table_id", reservation.get("table_id")), "table_id")
            if table_id is not None:
                table = connection.execute("SELECT * FROM dining_tables WHERE id = ? AND branch_id = ?", (table_id, reservation["branch_id"])).fetchone()
                if not table:
                    raise ValidationError("table_id does not exist in this branch")
            connection.execute(
                "UPDATE reservations SET status = ?, table_id = ?, starts_at = ?, party_size = ? WHERE id = ?",
                (status, table_id, payload.get("starts_at", reservation["starts_at"]), self._positive_int(payload.get("party_size", reservation["party_size"]), "party_size"), reservation_id),
            )
            if table_id is not None and status == "seated":
                connection.execute("UPDATE dining_tables SET status = 'seated' WHERE id = ?", (table_id,))
            elif table_id is not None and status in {"cancelled", "completed"}:
                connection.execute("UPDATE dining_tables SET status = 'available' WHERE id = ?", (table_id,))
            return connection.execute("SELECT * FROM reservations WHERE id = ?", (reservation_id,)).fetchone()

    def list_inventory(self, principal: Principal | None = None, branch_id: int | None = None) -> list[dict[str, Any]]:
        principal = principal or self.legacy_principal()
        self.require(principal, "inventory:read")
        branch_id = self.resolve_branch_id(principal, branch_id)
        with self.database.connect() as connection:
            rows = connection.execute("SELECT * FROM inventory_items WHERE branch_id = ? ORDER BY name", (branch_id,)).fetchall()
        return [{**row, "low_stock": row["quantity"] < row["par_level"]} for row in rows]

    def _normalize_items(self, connection, branch_id: int, items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], Decimal]:
        normalized_items: list[dict[str, Any]] = []
        subtotal = Decimal("0")
        for item in items:
            menu_item_id = item.get("menu_item_id")
            quantity = self._positive_int(item.get("quantity"), "item quantity")
            menu_item = connection.execute(
                "SELECT * FROM menu_items WHERE id = ? AND branch_id = ? AND available = 1", (menu_item_id, branch_id)
            ).fetchone()
            if not menu_item:
                raise ValidationError(f"menu item {menu_item_id} is unavailable or missing for this branch")
            unit_price = Decimal(menu_item["price"])
            line_total = unit_price * quantity
            subtotal += line_total
            normalized_items.append({"menu_item_id": menu_item["id"], "item_name": menu_item["name"], "quantity": quantity, "unit_price": money(unit_price), "line_total": money(line_total)})
        return normalized_items, subtotal

    def _insert_order_items(self, connection, order_id: int, items: list[dict[str, Any]]) -> None:
        for item in items:
            connection.execute(
                "INSERT INTO order_items (order_id, menu_item_id, item_name, quantity, unit_price, line_total) VALUES (?, ?, ?, ?, ?, ?)",
                (order_id, item["menu_item_id"], item["item_name"], item["quantity"], item["unit_price"], item["line_total"]),
            )

    def _tax_breakdown(self, subtotal: Decimal, discount: Decimal) -> dict[str, str]:
        taxable = max(Decimal("0"), subtotal - discount)
        tax = taxable * TAX_RATE
        half = tax / Decimal("2")
        return {"cgst": money(half), "sgst": money(half), "tax": money(tax), "total": money(taxable + tax)}

    def _recalculate_order_totals(self, connection, order_id: int, discount: Decimal) -> None:
        subtotal_value = connection.execute(
            "SELECT COALESCE(SUM(CAST(line_total AS REAL)), 0) AS subtotal FROM order_items WHERE order_id = ?", (order_id,)
        ).fetchone()["subtotal"]
        subtotal = Decimal(str(subtotal_value))
        if discount > subtotal:
            raise ValidationError("discount_total cannot exceed subtotal")
        tax_parts = self._tax_breakdown(subtotal, discount)
        connection.execute(
            "UPDATE orders SET subtotal = ?, discount_total = ?, tax = ?, cgst = ?, sgst = ?, total = ?, updated_at = ? WHERE id = ?",
            (money(subtotal), money(discount), tax_parts["tax"], tax_parts["cgst"], tax_parts["sgst"], tax_parts["total"], utc_now_iso(), order_id),
        )

    def _assert_stock_available(self, connection, branch_id: int, items: list[dict[str, Any]]) -> None:
        required: dict[int, Decimal] = {}
        for item in items:
            ingredients = connection.execute(
                """
                SELECT inventory_item_id, quantity_required
                FROM menu_item_ingredients
                WHERE menu_item_id = ?
                """,
                (item["menu_item_id"],),
            ).fetchall()
            for ingredient in ingredients:
                required[ingredient["inventory_item_id"]] = required.get(ingredient["inventory_item_id"], Decimal("0")) + Decimal(str(ingredient["quantity_required"])) * item["quantity"]
        for inventory_item_id, needed in required.items():
            stock = connection.execute(
                "SELECT * FROM inventory_items WHERE id = ? AND branch_id = ?", (inventory_item_id, branch_id)
            ).fetchone()
            if not stock or Decimal(str(stock["quantity"])) < needed:
                name = stock["name"] if stock else f"inventory item {inventory_item_id}"
                raise ValidationError(f"insufficient stock for {name}")

    def _deduct_stock(self, connection, order_id: int, branch_id: int) -> None:
        items = connection.execute("SELECT menu_item_id, quantity FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
        self._assert_stock_available(connection, branch_id, items)
        for item in items:
            ingredients = connection.execute(
                "SELECT inventory_item_id, quantity_required FROM menu_item_ingredients WHERE menu_item_id = ?", (item["menu_item_id"],)
            ).fetchall()
            for ingredient in ingredients:
                decrement = Decimal(str(ingredient["quantity_required"])) * item["quantity"]
                connection.execute(
                    "UPDATE inventory_items SET quantity = quantity - ? WHERE id = ? AND branch_id = ?",
                    (float(decrement), ingredient["inventory_item_id"], branch_id),
                )

    def _current_items_plus(self, connection, order_id: int, additions: list[dict[str, Any]]) -> list[dict[str, Any]]:
        rows = connection.execute("SELECT menu_item_id, quantity FROM order_items WHERE order_id = ?", (order_id,)).fetchall()
        current = [{"menu_item_id": row["menu_item_id"], "quantity": row["quantity"]} for row in rows]
        current.extend({"menu_item_id": row["menu_item_id"], "quantity": row["quantity"]} for row in additions)
        return current

    def _record_customer_loyalty(self, connection, order: dict[str, Any]) -> None:
        customer_id = order.get("customer_id")
        if not customer_id:
            return
        points = int(Decimal(order["total"]).quantize(Decimal("1")))
        now = utc_now_iso()
        connection.execute(
            "UPDATE customers SET loyalty_points = loyalty_points + ?, total_spend = printf('%.2f', CAST(total_spend AS REAL) + ?), visits = visits + 1, updated_at = ? WHERE id = ?",
            (points, float(Decimal(order["total"])), now, customer_id),
        )
        connection.execute(
            "INSERT INTO loyalty_transactions (customer_id, order_id, points, reason, created_at) VALUES (?, ?, ?, ?, ?)",
            (customer_id, order["id"], points, "order_paid", now),
        )

    def _finalize_paid_order(self, connection, order: dict[str, Any], payload: dict[str, Any], principal: Principal) -> None:
        mode = payload.get("payment_mode") or order.get("payment_mode") or "cash"
        if mode not in PAYMENT_MODES:
            raise ValidationError(f"payment_mode must be one of {sorted(PAYMENT_MODES)}")
        if not order.get("inventory_deducted"):
            self._deduct_stock(connection, order["id"], order["branch_id"])
            self._record_customer_loyalty(connection, order)
            connection.execute("UPDATE orders SET inventory_deducted = 1 WHERE id = ?", (order["id"],))
        now = utc_now_iso()
        existing_payments = connection.execute(
            "SELECT COALESCE(SUM(CAST(amount AS REAL)), 0) AS paid FROM order_payments WHERE order_id = ?", (order["id"],)
        ).fetchone()["paid"]
        if money(existing_payments) != money(order["total"]):
            connection.execute("DELETE FROM order_payments WHERE order_id = ?", (order["id"],))
            connection.execute(
                "INSERT INTO order_payments (order_id, bill_name, payment_mode, amount, created_at, created_by) VALUES (?, 'Bill 1', ?, ?, ?, ?)",
                (order["id"], mode, order["total"], now, None if principal.legacy else principal.id),
            )
            connection.execute("UPDATE orders SET payment_mode = ? WHERE id = ?", (mode, order["id"]))
        if order.get("table_id"):
            connection.execute("UPDATE dining_tables SET status = 'cleaning' WHERE id = ?", (order["table_id"],))
        self._audit_order(connection, order["id"], principal, "order_paid", {"payment_mode": mode, "total": order["total"]})

    def _get_order_for_update(self, connection, order_id: int, principal: Principal) -> dict[str, Any]:
        order = connection.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
        if not order:
            raise NotFoundError("order not found")
        self.resolve_branch_id(principal, order["branch_id"])
        return order

    def _get_table_for_update(self, connection, table_id: int, principal: Principal) -> dict[str, Any]:
        table = connection.execute("SELECT * FROM dining_tables WHERE id = ?", (table_id,)).fetchone()
        if not table:
            raise NotFoundError("table not found")
        self.resolve_branch_id(principal, table["branch_id"])
        return table

    def _audit_order(self, connection, order_id: int, principal: Principal, action: str, details: dict[str, Any]) -> None:
        connection.execute(
            "INSERT INTO order_audit_log (order_id, actor_id, action, details, created_at) VALUES (?, ?, ?, ?, ?)",
            (order_id, None if principal.legacy else principal.id, action, json.dumps(details, default=str), utc_now_iso()),
        )

    def _audit_table(self, connection, branch_id: int, principal: Principal, action: str, details: dict[str, Any]) -> None:
        order = connection.execute(
            "SELECT id FROM orders WHERE branch_id = ? ORDER BY id LIMIT 1", (branch_id,)
        ).fetchone()
        if order:
            self._audit_order(connection, order["id"], principal, action, details)

    def _money_row(self, row: dict[str, Any], keys: set[str]) -> dict[str, Any]:
        return {key: money(value) if key in keys else value for key, value in row.items()}

    def _optional_int(self, value: Any, label: str = "branch_id") -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError(f"{label} must be an integer") from exc

    def _decimal_input(self, value: Any, label: str) -> Decimal:
        try:
            return Decimal(str(value))
        except (InvalidOperation, TypeError, ValueError) as exc:
            raise ValidationError(f"{label} must be numeric") from exc

    def _money_input(self, value: Any, label: str) -> Decimal:
        parsed = self._decimal_input(value, label)
        if not parsed.is_finite():
            raise ValidationError(f"{label} must be finite")
        return parsed

    def _positive_int(self, value: Any, label: str) -> int:
        try:
            parsed = int(value)
        except (TypeError, ValueError, InvalidOperation) as exc:
            raise ValidationError(f"{label} must be an integer") from exc
        if parsed <= 0:
            raise ValidationError(f"{label} must be greater than zero")
        return parsed
