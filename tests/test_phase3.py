from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from servenova.db import Database
from servenova.services import PermissionDeniedError, ServeNovaService, ValidationError


class ServeNovaPhase3POSTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tempdir.name) / "phase3.sqlite3")
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")
        self.kitchen = self.service.authenticate_token("dev-kitchen-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def create_basic_order(self, table_id: int | None = 1) -> dict:
        return self.service.create_order(
            {
                "guest_name": "Phase Three",
                "branch_id": 1,
                "table_id": table_id,
                "items": [{"menu_item_id": 1, "quantity": 1}],
            },
            self.captain,
        )

    def test_kot_transitions_are_permission_based(self) -> None:
        order = self.create_basic_order()

        preparing = self.service.update_kot(order["id"], {"kot_status": "preparing"}, self.kitchen)

        self.assertEqual(preparing["kot_status"], "preparing")
        with self.assertRaises(PermissionDeniedError):
            self.service.update_kot(order["id"], {"kot_status": "ready"}, self.cashier)

    def test_hold_resume_cancel_and_audit_history(self) -> None:
        order = self.create_basic_order()

        held = self.service.hold_order(order["id"], {"reason": "Guest delayed"}, self.captain)
        resumed = self.service.resume_order(order["id"], self.captain)
        cancelled = self.service.cancel_order(order["id"], {"reason": "Guest left"}, self.captain)

        self.assertEqual(held["hold_reason"], "Guest delayed")
        self.assertIsNone(resumed["hold_reason"])
        self.assertEqual(cancelled["status"], "cancelled")
        actions = [entry["action"] for entry in cancelled["history"]]
        self.assertIn("order_held", actions)
        self.assertIn("order_resumed", actions)
        self.assertIn("order_cancelled", actions)

    def test_modify_order_items_recalculates_gst_totals(self) -> None:
        order = self.create_basic_order()

        updated = self.service.modify_order_items(
            order["id"],
            {"action": "add", "menu_item_id": 2, "quantity": 2},
            self.captain,
        )

        self.assertEqual(updated["subtotal"], "32.00")
        self.assertEqual(updated["tax"], "2.64")
        self.assertEqual(updated["cgst"], "1.32")
        self.assertEqual(updated["sgst"], "1.32")
        self.assertEqual(updated["total"], "34.64")

    def test_discount_split_bill_and_payment_preserve_split_records(self) -> None:
        order = self.create_basic_order(table_id=None)
        discounted = self.service.apply_discount(order["id"], {"discount_total": "1.00"}, self.cashier)

        self.assertEqual(discounted["discount_total"], "1.00")
        self.assertEqual(discounted["total"], "12.99")

        split = self.service.split_bill(
            order["id"],
            {
                "splits": [
                    {"bill_name": "Cash part", "payment_mode": "cash", "amount": "7.00"},
                    {"bill_name": "UPI part", "payment_mode": "upi", "amount": "5.99"},
                ]
            },
            self.cashier,
        )
        paid = self.service.update_order(order["id"], {"status": "paid", "payment_mode": "card"}, self.cashier)

        self.assertEqual(len(split["payments"]), 2)
        self.assertEqual(len(paid["payments"]), 2)
        self.assertEqual(paid["status"], "paid")

    def test_inventory_blocks_unavailable_stock_and_deducts_on_payment(self) -> None:
        with self.database.connect() as connection:
            connection.execute("UPDATE inventory_items SET quantity = 0 WHERE name = 'Burrata' AND branch_id = 1")
        with self.assertRaises(ValidationError):
            self.create_basic_order()

        with self.database.connect() as connection:
            connection.execute("UPDATE inventory_items SET quantity = 2 WHERE name = 'Burrata' AND branch_id = 1")
        order = self.create_basic_order(table_id=None)
        self.service.update_order(order["id"], {"status": "paid", "payment_mode": "cash"}, self.cashier)
        inventory = {item["name"]: item for item in self.service.list_inventory(self.owner, branch_id=1)}

        self.assertEqual(inventory["Burrata"]["quantity"], 1)

    def test_table_transfer_merge_and_split_preserve_orders(self) -> None:
        first = self.create_basic_order(table_id=1)
        second = self.service.create_order(
            {
                "guest_name": "Merge Guest",
                "branch_id": 1,
                "table_id": 2,
                "items": [{"menu_item_id": 2, "quantity": 1}],
            },
            self.captain,
        )
        transfer = self.service.transfer_table(1, {"target_table_id": 2}, self.captain)
        merge = self.service.merge_tables(3, {"source_table_ids": [2]}, self.captain)
        moved_order = self.service.get_order(first["id"], self.captain)

        self.assertEqual(transfer["transferred_orders"], 1)
        self.assertGreaterEqual(merge["merged_orders"], 2)
        self.assertEqual(moved_order["table_id"], 3)

        split = self.service.split_table(
            3,
            {"target_table_id": 1, "order_id": second["id"], "order_item_ids": [second["items"][0]["id"]]},
            self.captain,
        )

        self.assertEqual(split["new_order"]["table_id"], 1)
        self.assertEqual(len(split["new_order"]["items"]), 1)


if __name__ == "__main__":
    unittest.main()
