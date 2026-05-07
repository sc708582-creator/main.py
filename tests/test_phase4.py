from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from servenova.db import Database
from servenova.services import ServeNovaService


class ServeNovaPhase4ManagementTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tempdir.name) / "phase4.sqlite3")
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_procurement_receiving_increases_stock_and_updates_cost(self) -> None:
        vendors = self.service.list_vendors(self.owner, branch_id=1)
        inventory_before = {item["name"]: item for item in self.service.list_inventory(self.owner, branch_id=1)}
        rice_id = inventory_before["Arborio rice"]["id"]

        purchase_order = self.service.create_purchase_order(
            {
                "branch_id": 1,
                "vendor_id": vendors[0]["id"],
                "items": [{"inventory_item_id": rice_id, "quantity": 5, "unit_cost": "2.75"}],
            },
            self.owner,
        )
        received = self.service.receive_purchase_order(purchase_order["id"], self.owner)
        inventory_after = {item["name"]: item for item in self.service.list_inventory(self.owner, branch_id=1)}

        self.assertEqual(received["status"], "received")
        self.assertEqual(inventory_after["Arborio rice"]["quantity"], inventory_before["Arborio rice"]["quantity"] + 5)
        self.assertEqual(inventory_after["Arborio rice"]["cost_per_unit"], "2.75")

    def test_customer_loyalty_updates_when_customer_order_is_paid(self) -> None:
        customer = self.service.create_customer(
            {"branch_id": 1, "name": "Loyal Guest", "phone": "+1555123456", "email": "loyal@example.local"},
            self.cashier,
        )
        order = self.service.create_order(
            {
                "guest_name": "Loyal Guest",
                "branch_id": 1,
                "customer_id": customer["id"],
                "items": [{"menu_item_id": 2, "quantity": 1}],
            },
            self.captain,
        )

        self.service.update_order(order["id"], {"status": "paid", "payment_mode": "upi"}, self.cashier)
        customers = {row["phone"]: row for row in self.service.list_customers(self.cashier, branch_id=1)}

        self.assertEqual(customers["+1555123456"]["visits"], 1)
        self.assertGreater(customers["+1555123456"]["loyalty_points"], 0)
        self.assertEqual(customers["+1555123456"]["total_spend"], "10.28")

    def test_reports_include_revenue_profitability_inventory_value_and_settings(self) -> None:
        order = self.service.create_order(
            {
                "guest_name": "Report Guest",
                "branch_id": 1,
                "items": [{"menu_item_id": 3, "quantity": 1}],
            },
            self.captain,
        )
        self.service.update_order(order["id"], {"status": "paid", "payment_mode": "card"}, self.cashier)

        report = self.service.owner_report(self.owner, branch_id=1)
        recipes = self.service.recipe_profitability(self.owner, branch_id=1)
        setting = self.service.update_setting(
            {"branch_id": 1, "key": "receipt.footer", "value": "Come back soon"},
            self.owner,
        )
        settings = self.service.list_settings(self.owner, branch_id=1)

        self.assertGreater(float(report["revenue"]), 0)
        self.assertGreater(float(report["inventory_value"]), 0)
        self.assertTrue(any(item["name"] == "Herb Roasted Salmon" for item in recipes))
        self.assertEqual(setting["value"], "Come back soon")
        self.assertTrue(any(row["key"] == "receipt.footer" for row in settings))


if __name__ == "__main__":
    unittest.main()
