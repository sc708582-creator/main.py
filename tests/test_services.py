from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from servenova.db import Database
from servenova.services import ServeNovaService, ValidationError


class ServeNovaServiceTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tempdir.name) / "test.sqlite3")
        self.database.initialize()
        self.service = ServeNovaService(self.database)

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_seeded_dashboard_contains_operational_metrics(self) -> None:
        dashboard = self.service.dashboard()

        self.assertIn("metrics", dashboard)
        self.assertGreaterEqual(dashboard["metrics"]["open_orders"], 1)
        self.assertGreaterEqual(dashboard["metrics"]["upcoming_reservations"], 1)

    def test_create_order_calculates_totals_and_updates_table(self) -> None:
        order = self.service.create_order(
            {
                "guest_name": "Jamie Rivera",
                "table_id": 1,
                "items": [{"menu_item_id": 1, "quantity": 2}],
            }
        )

        self.assertEqual(order["guest_name"], "Jamie Rivera")
        self.assertEqual(order["subtotal"], "26.00")
        self.assertEqual(order["tax"], "2.15")
        self.assertEqual(order["total"], "28.15")
        self.assertEqual(len(order["items"]), 1)
        table = next(table for table in self.service.list_tables() if table["id"] == 1)
        self.assertEqual(table["status"], "seated")

    def test_create_order_rejects_unavailable_menu_item(self) -> None:
        with self.database.connect() as connection:
            connection.execute("UPDATE menu_items SET available = 0 WHERE id = 1")

        with self.assertRaises(ValidationError):
            self.service.create_order(
                {
                    "guest_name": "Unavailable Item",
                    "items": [{"menu_item_id": 1, "quantity": 1}],
                }
            )

    def test_paid_order_moves_table_to_cleaning(self) -> None:
        order = self.service.create_order(
            {
                "guest_name": "Taylor Kim",
                "table_id": 1,
                "items": [{"menu_item_id": 2, "quantity": 1}],
            }
        )

        paid = self.service.update_order(order["id"], {"status": "paid"})

        self.assertEqual(paid["status"], "paid")
        table = next(table for table in self.service.list_tables() if table["id"] == 1)
        self.assertEqual(table["status"], "cleaning")


if __name__ == "__main__":
    unittest.main()
