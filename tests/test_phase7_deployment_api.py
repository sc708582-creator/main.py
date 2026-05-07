from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.request import Request, urlopen

from servenova.config import AppConfig
from servenova.db import Database
from servenova.server import create_server
from servenova.services import ServeNovaService, ValidationError


class ServeNovaDeploymentApiReadinessTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.tempdir.name) / "phase7.sqlite3"
        self.database = Database(self.database_path)
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_invoice_and_payment_reconciliation_match_paid_order(self) -> None:
        order = self.service.create_order(
            {"guest_name": "Invoice Guest", "branch_id": 1, "items": [{"menu_item_id": 1, "quantity": 1}]},
            self.captain,
        )
        paid = self.service.update_order(order["id"], {"status": "paid", "payment_mode": "card"}, self.cashier)

        invoice = self.service.get_invoice(paid["id"], self.owner)
        reconciliation = self.service.payment_reconciliation(self.owner, branch_id=1)

        self.assertEqual(invoice["invoice_number"], f"SN-01-{paid['id']:06d}")
        self.assertEqual(invoice["balance_due"], "0.00")
        self.assertEqual(reconciliation["variance"], "0.00")
        self.assertFalse(reconciliation["exceptions"])

    def test_unavailable_table_rejects_new_order(self) -> None:
        with self.database.connect() as connection:
            connection.execute("UPDATE dining_tables SET status = 'cleaning' WHERE id = 1")

        with self.assertRaises(ValidationError):
            self.service.create_order(
                {"guest_name": "Blocked Table", "branch_id": 1, "table_id": 1, "items": [{"menu_item_id": 1, "quantity": 1}]},
                self.captain,
            )

    def test_http_readiness_pagination_filtering_and_invoice_contracts(self) -> None:
        order = self.service.create_order(
            {"guest_name": "Mobile Guest", "branch_id": 1, "items": [{"menu_item_id": 2, "quantity": 1}]},
            self.captain,
        )
        self.service.update_order(order["id"], {"status": "paid", "payment_mode": "upi"}, self.cashier)
        config = AppConfig("127.0.0.1", 0, self.database_path, 1_000_000, "http://localhost:3000", False)
        server = create_server("127.0.0.1", 0, self.database_path, config)
        try:
            host, port = server.server_address
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            token = self._json_request(host, port, "/api/auth/login", method="POST", body={"role": "owner"})["token"]
            readiness = self._json_request(host, port, "/api/readiness", token=token)
            orders = self._json_request(host, port, "/api/orders?branch_id=1&page=1&per_page=1&status=paid&search=Mobile", token=token)
            invoice = self._json_request(host, port, f"/api/orders/{order['id']}/invoice", token=token)
            reconciliation = self._json_request(host, port, "/api/reports/payments?branch_id=1", token=token)

            self.assertEqual(readiness["status"], "ready")
            self.assertEqual(orders["pagination"]["per_page"], 1)
            self.assertEqual(orders["data"][0]["guest_name"], "Mobile Guest")
            self.assertIn("invoice_number", invoice)
            self.assertEqual(reconciliation["variance"], "0.00")
        finally:
            server.shutdown()
            server.server_close()

    def _json_request(self, host: str, port: int, path: str, token: str | None = None, method: str = "GET", body: dict | None = None) -> dict:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = Request(f"http://{host}:{port}{path}", data=data, headers=headers, method=method)
        with urlopen(request, timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))


if __name__ == "__main__":
    unittest.main()
