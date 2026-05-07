from __future__ import annotations

import json
import tempfile
import unittest
from http import HTTPStatus
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from servenova.config import AppConfig
from servenova.db import Database
from servenova.server import create_server
from servenova.services import PermissionDeniedError, ServeNovaService, ValidationError


class ServeNovaProductionHardeningTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.tempdir.name) / "hardening.sqlite3"
        self.database = Database(self.database_path)
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")
        self.kitchen = self.service.authenticate_token("dev-kitchen-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_terminal_orders_cannot_be_mutated_or_cancelled_after_payment(self) -> None:
        order = self.service.create_order(
            {"guest_name": "Terminal", "branch_id": 1, "table_id": 1, "items": [{"menu_item_id": 1, "quantity": 1}]},
            self.captain,
        )
        paid = self.service.update_order(order["id"], {"status": "paid", "payment_mode": "cash"}, self.cashier)
        table = next(row for row in self.service.list_tables(self.owner, branch_id=1) if row["id"] == 1)

        self.assertEqual(paid["status"], "paid")
        self.assertEqual(table["status"], "cleaning")
        with self.assertRaises(ValidationError):
            self.service.cancel_order(order["id"], {"reason": "too late"}, self.captain)
        with self.assertRaises(ValidationError):
            self.service.hold_order(order["id"], {"reason": "too late"}, self.captain)
        with self.assertRaises(ValidationError):
            self.service.update_kot(order["id"], {"kot_status": "ready"}, self.kitchen)

    def test_branch_isolation_and_validation_failures_are_consistent(self) -> None:
        with self.assertRaises(PermissionDeniedError):
            self.service.create_order(
                {"guest_name": "Wrong Branch", "branch_id": 2, "items": [{"menu_item_id": 6, "quantity": 1}]},
                self.captain,
            )
        with self.assertRaises(ValidationError):
            self.service.create_menu_item({"branch_id": 1, "name": "Bad Price", "price": "abc"}, self.captain)
        with self.assertRaises(ValidationError):
            self.service.create_purchase_order({"branch_id": 1, "vendor_id": 1, "items": []}, self.owner)

    def test_reservations_require_available_tables(self) -> None:
        self.service.create_order(
            {"guest_name": "Seated", "branch_id": 1, "table_id": 1, "items": [{"menu_item_id": 1, "quantity": 1}]},
            self.captain,
        )
        with self.assertRaises(ValidationError):
            self.service.create_reservation(
                {"branch_id": 1, "guest_name": "Conflict", "party_size": 2, "starts_at": "2026-05-06T20:00:00+00:00", "table_id": 1},
                self.captain,
            )

    def test_audit_visibility_and_request_size_guard(self) -> None:
        order = self.service.create_order(
            {"guest_name": "Audit", "branch_id": 1, "items": [{"menu_item_id": 2, "quantity": 1}]},
            self.captain,
        )
        self.service.hold_order(order["id"], {"reason": "audit check"}, self.captain)
        audit = self.service.list_audit_log(self.owner, branch_id=1)

        self.assertTrue(any(row["action"] == "order_held" for row in audit))

        config = AppConfig("127.0.0.1", 0, self.database_path, 10, None, False)
        server = create_server("127.0.0.1", 0, self.database_path, config)
        try:
            host, port = server.server_address
            import threading

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            request = Request(
                f"http://{host}:{port}/api/auth/login",
                data=json.dumps({"role": "owner", "padding": "x" * 20}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with self.assertRaises(HTTPError) as context:
                urlopen(request, timeout=2)
            context.exception.close()
            self.assertEqual(context.exception.code, HTTPStatus.BAD_REQUEST.value)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
