from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from servenova.db import Database
from servenova.services import ServeNovaService


class ServeNovaPhase5ReportingAdminTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Database(Path(self.tempdir.name) / "phase5.sqlite3")
        self.database.initialize()
        self.service = ServeNovaService(self.database)
        self.owner = self.service.authenticate_token("dev-owner-token")
        self.captain = self.service.authenticate_token("dev-captain-token")
        self.cashier = self.service.authenticate_token("dev-cashier-token")

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def paid_order(self, menu_item_id: int = 1) -> dict:
        order = self.service.create_order(
            {"guest_name": "Report Flow", "branch_id": 1, "items": [{"menu_item_id": menu_item_id, "quantity": 1}]},
            self.captain,
        )
        return self.service.update_order(order["id"], {"status": "paid", "payment_mode": "card"}, self.cashier)

    def test_deep_reports_cover_sales_items_staff_tax_peaks_and_branches(self) -> None:
        self.paid_order(1)
        self.paid_order(3)

        daily = self.service.sales_report(self.owner, "daily", branch_id=1)
        monthly = self.service.sales_report(self.owner, "monthly", branch_id=1)
        yearly = self.service.sales_report(self.owner, "yearly", branch_id=1)
        peaks = self.service.peak_hours_report(self.owner, branch_id=1)
        items = self.service.item_sales_report(self.owner, branch_id=1)
        staff = self.service.staff_productivity_report(self.owner, branch_id=1)
        tax = self.service.tax_report(self.owner, branch_id=1)
        branches = self.service.branch_comparison_report(self.owner)

        self.assertEqual(daily["period"], "daily")
        self.assertTrue(monthly["rows"])
        self.assertTrue(yearly["rows"])
        self.assertTrue(peaks)
        self.assertTrue(any(row["item_name"] == "Citrus Burrata" for row in items))
        self.assertTrue(any(row["name"] == "Camila Captain" for row in staff))
        self.assertGreater(float(tax["cgst"]), 0)
        self.assertEqual({branch["branch_name"] for branch in branches}, {"Downtown", "Riverside"})

    def test_reservation_workflow_seats_and_releases_table(self) -> None:
        reservation = self.service.create_reservation(
            {"branch_id": 1, "guest_name": "Booked Guest", "party_size": 2, "starts_at": "2026-05-06T18:00:00+00:00", "table_id": 1},
            self.captain,
        )
        seated = self.service.update_reservation(reservation["id"], {"status": "seated"}, self.captain)
        completed = self.service.update_reservation(reservation["id"], {"status": "completed"}, self.captain)
        table = next(row for row in self.service.list_tables(self.owner, branch_id=1) if row["id"] == 1)

        self.assertEqual(seated["status"], "seated")
        self.assertEqual(completed["status"], "completed")
        self.assertEqual(table["status"], "available")

    def test_admin_menu_pricing_branch_config_and_customer_insights(self) -> None:
        item = self.service.create_menu_item(
            {"branch_id": 1, "name": "Seasonal Tart", "category": "Desserts", "price": "12.50"},
            self.captain,
        )
        updated_item = self.service.update_menu_item(item["id"], {"price": "14.00", "available": False}, self.captain)
        branch = self.service.update_branch(1, {"address": "101 Updated Market Street"}, self.captain)
        customer = self.service.create_customer({"branch_id": 1, "name": "Repeat Guest", "phone": "+1555999000"}, self.cashier)
        for _ in range(2):
            order = self.service.create_order(
                {"guest_name": "Repeat Guest", "branch_id": 1, "customer_id": customer["id"], "items": [{"menu_item_id": 2, "quantity": 1}]},
                self.captain,
            )
            self.service.update_order(order["id"], {"status": "paid", "payment_mode": "cash"}, self.cashier)
        insights = self.service.customer_insights(self.cashier, branch_id=1)

        self.assertEqual(updated_item["price"], "14.00")
        self.assertFalse(updated_item["available"])
        self.assertEqual(branch["address"], "101 Updated Market Street")
        self.assertGreaterEqual(insights["repeat_customers"], 1)


if __name__ == "__main__":
    unittest.main()
