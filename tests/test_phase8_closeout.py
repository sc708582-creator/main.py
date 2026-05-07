from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from servenova.config import AppConfig
from servenova.db import Database
from servenova.server import create_server
from servenova.services import ServeNovaService, ValidationError


class ServeNovaFinalCloseoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.tempdir.name) / "closeout.sqlite3"
        self.database = Database(self.database_path)
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")
        self.kitchen = self.service.authenticate_token("dev-kitchen-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_realistic_table_order_kot_payment_inventory_loyalty_reporting_flow(self) -> None:
        customer = self.service.create_customer({"branch_id": 1, "name": "Closeout Guest", "phone": "+1555777000"}, self.cashier)
        before_inventory = {item["name"]: item for item in self.service.list_inventory(self.owner, branch_id=1)}
        order = self.service.create_order(
            {
                "guest_name": "Closeout Guest",
                "branch_id": 1,
                "table_id": 1,
                "customer_id": customer["id"],
                "items": [{"menu_item_id": 1, "quantity": 1}],
            },
            self.captain,
        )
        self.service.update_kot(order["id"], {"kot_status": "preparing"}, self.kitchen)
        self.service.update_kot(order["id"], {"kot_status": "ready"}, self.kitchen)
        self.service.update_order(order["id"], {"status": "served"}, self.captain)
        paid = self.service.update_order(order["id"], {"status": "paid", "payment_mode": "upi"}, self.cashier)
        invoice = self.service.get_invoice(order["id"], self.owner)
        reconciliation = self.service.payment_reconciliation(self.owner, branch_id=1)
        after_inventory = {item["name"]: item for item in self.service.list_inventory(self.owner, branch_id=1)}
        customers = {row["phone"]: row for row in self.service.list_customers(self.cashier, branch_id=1)}
        report = self.service.owner_report(self.owner, branch_id=1)
        table = next(row for row in self.service.list_tables(self.owner, branch_id=1) if row["id"] == 1)

        self.assertEqual(paid["inventory_deducted"], 1)
        self.assertEqual(after_inventory["Burrata"]["quantity"], before_inventory["Burrata"]["quantity"] - 1)
        self.assertEqual(customers["+1555777000"]["visits"], 1)
        self.assertEqual(invoice["balance_due"], "0.00")
        self.assertEqual(reconciliation["variance"], "0.00")
        self.assertGreater(float(report["revenue"]), 0)
        self.assertEqual(table["status"], "cleaning")

    def test_cancel_and_edit_edges_do_not_leave_stale_state(self) -> None:
        order = self.service.create_order(
            {"guest_name": "Cancel Edge", "branch_id": 1, "table_id": 1, "items": [{"menu_item_id": 1, "quantity": 1}]},
            self.captain,
        )
        self.service.hold_order(order["id"], {"reason": "guest paused"}, self.captain)
        cancelled = self.service.cancel_order(order["id"], {"reason": "guest left"}, self.captain)
        table = next(row for row in self.service.list_tables(self.owner, branch_id=1) if row["id"] == 1)

        self.assertEqual(cancelled["status"], "cancelled")
        self.assertIsNone(cancelled["hold_reason"])
        self.assertEqual(table["status"], "available")
        with self.assertRaises(ValidationError):
            self.service.modify_order_items(order["id"], {"action": "remove", "order_item_id": order["items"][0]["id"]}, self.captain)

        editable = self.service.create_order(
            {
                "guest_name": "Remove Edge",
                "branch_id": 1,
                "items": [{"menu_item_id": 1, "quantity": 1}, {"menu_item_id": 2, "quantity": 1}],
            },
            self.captain,
        )
        trimmed = self.service.modify_order_items(
            editable["id"], {"action": "remove", "order_item_id": editable["items"][0]["id"]}, self.captain
        )
        self.assertEqual(len(trimmed["items"]), 1)
        with self.assertRaises(ValidationError):
            self.service.modify_order_items(trimmed["id"], {"action": "remove", "order_item_id": trimmed["items"][0]["id"]}, self.captain)

    def test_init_only_and_options_cors_support_deployability(self) -> None:
        init_db = Path(self.tempdir.name) / "init-only.sqlite3"
        result = subprocess.run(
            [sys.executable, "-m", "servenova", "--database", str(init_db), "--init-only"],
            cwd=Path(__file__).resolve().parents[1],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("database initialized", result.stdout)
        self.assertTrue(init_db.exists())

        config = AppConfig("127.0.0.1", 0, self.database_path, 1_000_000, "https://app.example", False)
        server = create_server("127.0.0.1", 0, self.database_path, config)
        try:
            host, port = server.server_address
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            request = Request(f"http://{host}:{port}/api/readiness", method="OPTIONS")
            with urlopen(request, timeout=3) as response:
                self.assertEqual(response.status, 204)
                self.assertEqual(response.headers["Access-Control-Allow-Origin"], "https://app.example")
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
