from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from servenova.db import Database
from servenova.services import PermissionDeniedError, ServeNovaService


class ServeNovaPhase2Test(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tempdir.name) / "phase2.sqlite3")
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")
        self.kitchen = self.service.authenticate_token("dev-kitchen-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_owner_can_view_all_seeded_branches(self) -> None:
        branches = self.service.list_branches(self.owner)

        self.assertEqual([branch["code"] for branch in branches], ["DT", "RV"])

    def test_branch_aware_menu_and_dashboard_are_scoped(self) -> None:
        downtown_menu = self.service.list_menu(self.owner, branch_id=1)
        riverside_menu = self.service.list_menu(self.owner, branch_id=2)
        downtown_dashboard = self.service.dashboard(self.owner, branch_id=1)
        riverside_dashboard = self.service.dashboard(self.owner, branch_id=2)

        self.assertTrue(all(item["branch_id"] == 1 for item in downtown_menu))
        self.assertTrue(all(item["branch_id"] == 2 for item in riverside_menu))
        self.assertEqual(downtown_dashboard["metrics"]["open_orders"], 1)
        self.assertEqual(riverside_dashboard["metrics"]["open_orders"], 0)

    def test_branch_user_cannot_cross_branch_scope(self) -> None:
        with self.assertRaises(PermissionDeniedError):
            self.service.list_menu(self.captain, branch_id=2)

    def test_cashier_can_take_payment_but_cannot_create_order(self) -> None:
        order = self.service.create_order(
            {
                "guest_name": "Role Test",
                "branch_id": 1,
                "table_id": 1,
                "items": [{"menu_item_id": 1, "quantity": 1}],
            },
            self.captain,
        )

        paid = self.service.update_order(order["id"], {"status": "paid"}, self.cashier)

        self.assertEqual(paid["status"], "paid")
        with self.assertRaises(PermissionDeniedError):
            self.service.create_order(
                {
                    "guest_name": "Blocked",
                    "branch_id": 1,
                    "items": [{"menu_item_id": 1, "quantity": 1}],
                },
                self.cashier,
            )

    def test_kitchen_staff_can_prepare_but_not_take_payment(self) -> None:
        order = self.service.create_order(
            {
                "guest_name": "Kitchen Test",
                "branch_id": 1,
                "items": [{"menu_item_id": 2, "quantity": 1}],
            },
            self.captain,
        )

        preparing = self.service.update_order(order["id"], {"status": "preparing"}, self.kitchen)

        self.assertEqual(preparing["status"], "preparing")
        with self.assertRaises(PermissionDeniedError):
            self.service.update_order(order["id"], {"status": "paid"}, self.kitchen)


if __name__ == "__main__":
    unittest.main()
