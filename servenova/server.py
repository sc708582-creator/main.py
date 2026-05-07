"""HTTP server and routing for ServeNova."""

from __future__ import annotations

import argparse
import json
import mimetypes
import traceback
from uuid import uuid4
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .config import AppConfig
from .db import DEFAULT_DB_PATH, Database
from .services import AuthenticationError, NotFoundError, PermissionDeniedError, ServeNovaService, ValidationError

STATIC_DIR = Path(__file__).with_name("static")


class ApiResponse(Exception):
    """Internal control-flow exception used to send API responses."""

    def __init__(self, status: HTTPStatus, payload: dict[str, Any] | list[Any]) -> None:
        self.status = status
        self.payload = payload


class ServeNovaHandler(BaseHTTPRequestHandler):
    """Request handler for static assets and JSON REST endpoints."""

    service: ServeNovaService
    config: AppConfig
    server_version = "ServeNova/0.6"

    def do_GET(self) -> None:  # noqa: N802 - stdlib handler naming
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802 - stdlib handler naming
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802 - stdlib handler naming
        self._dispatch("PATCH")

    def do_OPTIONS(self) -> None:  # noqa: N802 - stdlib handler naming
        self.send_response(HTTPStatus.NO_CONTENT.value)
        if self.config.cors_origin:
            self.send_header("Access-Control-Allow-Origin", self.config.cors_origin)
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-ServeNova-Token")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, PATCH, OPTIONS")
        self.end_headers()

    def log_message(self, format: str, *args: Any) -> None:
        """Keep access logs concise and structured enough for local debugging."""

        print(f"{self.address_string()} - {format % args}")

    def _dispatch(self, method: str) -> None:
        parsed = urlparse(self.path)
        try:
            if parsed.path.startswith("/api/"):
                payload = self._route_api(method, parsed.path, parse_qs(parsed.query))
                self._send_json(HTTPStatus.OK, payload)
            elif method == "GET":
                self._send_static(parsed.path)
            else:
                raise ApiResponse(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method not allowed"})
        except ApiResponse as response:
            self._send_json(response.status, response.payload)
        except AuthenticationError as exc:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
        except PermissionDeniedError as exc:
            self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc)})
        except ValidationError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
        except NotFoundError as exc:
            self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc)})
        except json.JSONDecodeError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON body"})
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc) or "invalid resource identifier"})
        except Exception as exc:  # pragma: no cover - defensive API boundary
            error_id = uuid4().hex
            print(f"Unhandled ServeNova error {error_id}: {exc}")
            if self.config.debug_errors:
                traceback.print_exc()
            self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": "internal server error", "error_id": error_id})

    def _route_api(self, method: str, path: str, query: dict[str, list[str]]) -> dict[str, Any] | list[Any]:
        parts = [part for part in path.split("/") if part]
        branch_id = self._query_int(query, "branch_id")

        if path == "/api/auth/login" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.login(self._read_json()))

        principal = self._principal()
        if path == "/api/auth/me" and method == "GET":
            return self.service.me(principal)
        if path == "/api/health" and method == "GET":
            return self.service.health(principal)
        if path == "/api/readiness" and method == "GET":
            return self.service.readiness()
        if path == "/api/companies" and method == "GET":
            return self.service.list_companies(principal)
        if path == "/api/branches" and method == "GET":
            return self.service.list_branches(principal)
        if len(parts) == 3 and parts[:2] == ["api", "branches"] and method == "PATCH":
            return self.service.update_branch(int(parts[2]), self._read_json(), principal)

        if path == "/api/dashboard" and method == "GET":
            return self.service.dashboard(principal, branch_id)
        if path == "/api/tables" and method == "GET":
            return self.service.list_tables(principal, branch_id)
        if len(parts) == 3 and parts[:2] == ["api", "tables"] and method == "PATCH":
            return self.service.update_table(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "tables"] and parts[3] == "transfer" and method == "POST":
            return self.service.transfer_table(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "tables"] and parts[3] == "merge" and method == "POST":
            return self.service.merge_tables(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "tables"] and parts[3] == "split" and method == "POST":
            return self.service.split_table(int(parts[2]), self._read_json(), principal)
        if path == "/api/menu" and method == "GET":
            return self._maybe_paginate(self.service.list_menu(principal, branch_id, self._query_str(query, "category"), self._query_str(query, "search")), query)
        if path == "/api/menu/categories" and method == "GET":
            return self.service.list_menu_categories(principal, branch_id)
        if path == "/api/menu" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.create_menu_item(self._read_json(), principal))
        if len(parts) == 3 and parts[:2] == ["api", "menu"] and method == "PATCH":
            return self.service.update_menu_item(int(parts[2]), self._read_json(), principal)

        if path == "/api/orders" and method == "GET":
            return self._maybe_paginate(self.service.list_orders(principal, branch_id, self._query_str(query, "status"), self._query_str(query, "search")), query)
        if path == "/api/orders" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.create_order(self._read_json(), principal))
        if len(parts) == 3 and parts[:2] == ["api", "orders"] and method == "GET":
            return self.service.get_order(int(parts[2]), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "invoice" and method == "GET":
            return self.service.get_invoice(int(parts[2]), principal)
        if len(parts) == 3 and parts[:2] == ["api", "orders"] and method == "PATCH":
            return self.service.update_order(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "kot" and method == "PATCH":
            return self.service.update_kot(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "hold" and method == "POST":
            return self.service.hold_order(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "resume" and method == "POST":
            return self.service.resume_order(int(parts[2]), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "cancel" and method == "POST":
            return self.service.cancel_order(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "items" and method == "PATCH":
            return self.service.modify_order_items(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "discount" and method == "POST":
            return self.service.apply_discount(int(parts[2]), self._read_json(), principal)
        if len(parts) == 4 and parts[:2] == ["api", "orders"] and parts[3] == "split-bill" and method == "POST":
            return self.service.split_bill(int(parts[2]), self._read_json(), principal)
        if path == "/api/reservations" and method == "GET":
            return self._maybe_paginate(self.service.list_reservations(principal, branch_id, self._query_str(query, "status")), query)
        if path == "/api/reservations" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.create_reservation(self._read_json(), principal))
        if len(parts) == 3 and parts[:2] == ["api", "reservations"] and method == "PATCH":
            return self.service.update_reservation(int(parts[2]), self._read_json(), principal)

        if path == "/api/inventory" and method == "GET":
            return self.service.list_inventory(principal, branch_id)
        if path == "/api/vendors" and method == "GET":
            return self.service.list_vendors(principal, branch_id)
        if path == "/api/purchase-orders" and method == "GET":
            return self._maybe_paginate(self.service.list_purchase_orders(principal, branch_id), query)
        if path == "/api/purchase-orders" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.create_purchase_order(self._read_json(), principal))
        if len(parts) == 3 and parts[:2] == ["api", "purchase-orders"] and method == "GET":
            return self.service.get_purchase_order(int(parts[2]), principal)
        if len(parts) == 4 and parts[:2] == ["api", "purchase-orders"] and parts[3] == "receive" and method == "POST":
            return self.service.receive_purchase_order(int(parts[2]), principal)
        if path == "/api/customers" and method == "GET":
            return self._maybe_paginate(self.service.list_customers(principal, branch_id, self._query_str(query, "search")), query)
        if path == "/api/customers" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.create_customer(self._read_json(), principal))
        if path == "/api/reports/owner" and method == "GET":
            return self.service.owner_report(principal, branch_id)
        if path == "/api/reports/sales" and method == "GET":
            period = query.get("period", ["daily"])[0]
            return self.service.sales_report(principal, period, branch_id)
        if path == "/api/reports/peak-hours" and method == "GET":
            return self.service.peak_hours_report(principal, branch_id)
        if path == "/api/reports/items" and method == "GET":
            return self.service.item_sales_report(principal, branch_id)
        if path == "/api/reports/staff" and method == "GET":
            return self.service.staff_productivity_report(principal, branch_id)
        if path == "/api/reports/tax" and method == "GET":
            return self.service.tax_report(principal, branch_id)
        if path == "/api/reports/payments" and method == "GET":
            return self.service.payment_reconciliation(principal, branch_id)
        if path == "/api/reports/branches" and method == "GET":
            return self.service.branch_comparison_report(principal)
        if path == "/api/customers/insights" and method == "GET":
            return self.service.customer_insights(principal, branch_id)

        if path == "/api/reports/recipes" and method == "GET":
            return self.service.recipe_profitability(principal, branch_id)
        if path == "/api/audit" and method == "GET":
            return self._maybe_paginate(self.service.list_audit_log(principal, branch_id), query)
        if path == "/api/settings" and method == "GET":
            return self.service.list_settings(principal, branch_id)
        if path == "/api/settings" and method == "POST":
            raise ApiResponse(HTTPStatus.CREATED, self.service.update_setting(self._read_json(), principal))

        raise ApiResponse(HTTPStatus.NOT_FOUND, {"error": "route not found"})

    def _principal(self):
        header = self.headers.get("Authorization", "")
        token = None
        if header.lower().startswith("bearer "):
            token = header.split(" ", 1)[1].strip()
        elif self.headers.get("X-ServeNova-Token"):
            token = self.headers.get("X-ServeNova-Token")
        return self.service.authenticate_token(token)

    def _query_int(self, query: dict[str, list[str]], key: str) -> int | None:
        values = query.get(key)
        if not values or values[0] == "":
            return None
        return int(values[0])


    def _query_str(self, query: dict[str, list[str]], key: str) -> str | None:
        values = query.get(key)
        if not values or values[0] == "":
            return None
        return values[0]

    def _maybe_paginate(self, rows: list[Any], query: dict[str, list[str]]) -> dict[str, Any] | list[Any]:
        if "page" not in query and "per_page" not in query:
            return rows
        page = self._query_int(query, "page") or 1
        per_page = self._query_int(query, "per_page") or 50
        if per_page > 200:
            raise ValidationError("per_page cannot exceed 200")
        start = (page - 1) * per_page
        end = start + per_page
        return {
            "data": rows[start:end],
            "pagination": {
                "page": page,
                "per_page": per_page,
                "total": len(rows),
                "has_next": end < len(rows),
            },
        }

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("content-length", "0"))
        if length > self.config.max_request_bytes:
            raise ValidationError("request body is too large")
        if length == 0:
            return {}
        data = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValidationError("JSON body must be an object")
        return data

    def _send_json(self, status: HTTPStatus, payload: dict[str, Any] | list[Any]) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status.value)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if self.config.cors_origin:
            self.send_header("Access-Control-Allow-Origin", self.config.cors_origin)
        self.end_headers()
        self.wfile.write(body)

    def _send_static(self, path: str) -> None:
        relative = "index.html" if path in {"", "/"} else path.lstrip("/")
        target = (STATIC_DIR / relative).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            target = STATIC_DIR / "index.html"
        body = target.read_bytes()
        content_type = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(HTTPStatus.OK.value)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def create_server(host: str, port: int, database_path: str | Path = DEFAULT_DB_PATH, config: AppConfig | None = None) -> ThreadingHTTPServer:
    config = config or AppConfig.from_env()
    database = Database(database_path)
    database.initialize()
    service = ServeNovaService(database)
    handler = type("ConfiguredServeNovaHandler", (ServeNovaHandler,), {"service": service, "config": config})
    return ThreadingHTTPServer((host, port), handler)


def main() -> None:
    config = AppConfig.from_env()
    parser = argparse.ArgumentParser(description="Run the ServeNova restaurant management server")
    parser.add_argument("--host", default=config.host, help="host interface to bind")
    parser.add_argument("--port", default=config.port, type=int, help="port to bind")
    parser.add_argument("--database", default=str(config.database_path), help="SQLite database path")
    parser.add_argument("--init-only", action="store_true", help="initialize the SQLite database and exit")
    args = parser.parse_args()

    config = AppConfig(args.host, args.port, Path(args.database), config.max_request_bytes, config.cors_origin, config.debug_errors)
    if args.init_only:
        Database(args.database).initialize()
        print(f"ServeNova database initialized at {args.database}")
        return
    server = create_server(args.host, args.port, args.database, config)
    print(f"ServeNova running at http://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down ServeNova")
    finally:
        server.server_close()
