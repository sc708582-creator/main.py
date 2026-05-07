"""Domain model helpers for ServeNova.

The application persists records as SQLite rows, but these dataclasses keep API
serialization and validation explicit at the edges of the system.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

MONEY_QUANT = Decimal("0.01")
ORDER_STATUSES = {"open", "preparing", "ready", "served", "paid", "cancelled"}
TABLE_STATUSES = {"available", "seated", "reserved", "cleaning"}


def utc_now_iso() -> str:
    """Return an ISO-8601 UTC timestamp suitable for API responses."""

    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def money(value: Decimal | int | float | str) -> str:
    """Normalize a numeric value into a two-decimal money string."""

    return str(Decimal(str(value)).quantize(MONEY_QUANT, rounding=ROUND_HALF_UP))


@dataclass(frozen=True)
class Restaurant:
    id: int
    name: str
    timezone: str
    currency: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DiningTable:
    id: int
    restaurant_id: int
    name: str
    capacity: int
    status: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class MenuItem:
    id: int
    restaurant_id: int
    name: str
    category: str
    price: str
    available: bool

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["available"] = bool(self.available)
        data["price"] = money(self.price)
        return data
