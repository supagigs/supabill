"""Deleting a cancelled invoice (number reuse, files, Excel row, filed EDF) and deleting a draft EDF."""
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from supabill.api import edf, invoice
from supabill.supabill import calc
from supabill.supabill.tests.fixtures import make_user, payload, setup_basics


def _new():
	return invoice.create_invoice(payload(client_request_id=frappe.generate_hash()))["name"]


def _next():
	return frappe.db.get_single_value("SupaBill Settings", "next_invoice_number")


class TestDeleteInvoice(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_basics()

	def tearDown(self):
		frappe.set_user("Administrator")

	def test_latest_number_is_reused(self):
		name = _new()
		nxt = _next()
		invoice.cancel_invoice(name)
		out = invoice.delete_invoice(name)
		self.assertTrue(out["number_reused"])
		self.assertFalse(frappe.db.exists("SB Invoice", name))
		self.assertEqual(_next(), nxt - 1)
		self.assertEqual(_new(), name, "the next invoice gets the freed number")

	def test_older_number_keeps_counter(self):
		older, newer = _new(), _new()
		nxt = _next()
		invoice.cancel_invoice(older)
		out = invoice.delete_invoice(older)
		self.assertFalse(out["number_reused"])
		self.assertEqual(_next(), nxt, "no out-of-order numbers")
		self.assertTrue(frappe.db.exists("SB Invoice", newer))

	def test_only_cancelled_can_be_deleted(self):
		name = _new()
		with self.assertRaises(frappe.ValidationError):
			invoice.delete_invoice(name)

	def test_files_are_deleted(self):
		from supabill.api.output import attach_files
		name = _new()
		attach_files(name)
		self.assertTrue(frappe.get_all("File", filters={"attached_to_name": name}))
		invoice.cancel_invoice(name)
		out = invoice.delete_invoice(name)
		self.assertGreaterEqual(out["files_deleted"], 2)
		self.assertFalse(frappe.get_all("File", filters={"attached_to_doctype": "SB Invoice", "attached_to_name": name}))

	def test_blocked_by_filed_edf_allowed_with_draft(self):
		name = _new()
		month = str(frappe.db.get_value("SB Invoice", name, "invoice_date"))[:7]
		edf.get_edf(month)
		edf.mark_filed(month, "REF")
		invoice.cancel_invoice(name)
		with self.assertRaises(frappe.ValidationError):
			invoice.delete_invoice(name)
		edf.reopen(month)  # back to draft: the invoice can go and the draft drops its line
		invoice.delete_invoice(name)
		self.assertNotIn(name, [l["invoice"] for l in edf.get_edf(month)["lines"]])

	def test_excel_row_removed_and_rows_below_shift(self):
		name = _new()
		frappe.db.set_value("SB Invoice", name, {"excel_row": 7, "excel_sync_status": "Synced"})
		below = _new()
		frappe.db.set_value("SB Invoice", below, {"excel_row": 8, "excel_sync_status": "Synced"})
		invoice.cancel_invoice(name)
		calls = []

		class FakeGraph:
			def __init__(self, s): pass
			def header_and_rows(self):
				from supabill.supabill.excel import PULL
				header = ["Original Invoice Number", *PULL]
				return header, [["X", *[""] * len(PULL)], [name, *[""] * len(PULL)], [below, *[""] * len(PULL)]], 6
			def table(self): return "/t"
			def call(self, method, path, json=None):
				calls.append((method, path)); return {}, "req-1"

		frappe.db.set_single_value("SupaBill Settings", "excel_enabled", 1)
		try:
			with patch("supabill.supabill.excel.Graph", FakeGraph):
				out = invoice.delete_invoice(name)
		finally:
			frappe.db.set_single_value("SupaBill Settings", "excel_enabled", 0)
		self.assertEqual(calls, [("DELETE", "/t/rows/itemAt(index=1)")])
		self.assertIn("row 7", out["excel"])
		self.assertEqual(frappe.db.get_value("SB Invoice", below, "excel_row"), 7)

	def test_excel_unreachable_deletes_nothing(self):
		from supabill.supabill.excel import SyncError
		name = _new()
		frappe.db.set_value("SB Invoice", name, {"excel_row": 9, "excel_sync_status": "Synced"})
		invoice.cancel_invoice(name)
		frappe.db.set_single_value("SupaBill Settings", "excel_enabled", 1)
		try:
			with patch("supabill.supabill.excel.delete_row", side_effect=SyncError("Microsoft Graph unreachable")):
				with self.assertRaises(frappe.ValidationError):
					invoice.delete_invoice(name)
		finally:
			frappe.db.set_single_value("SupaBill Settings", "excel_enabled", 0)
		self.assertTrue(frappe.db.exists("SB Invoice", name))

	def test_manager_only(self):
		name = _new()
		invoice.cancel_invoice(name)
		frappe.set_user(make_user("del.user@example.com", "SupaBill User"))
		with self.assertRaises(frappe.PermissionError):
			invoice.delete_invoice(name)


class TestDeleteDraftEDF(IntegrationTestCase):
	MONTH = "2026-11"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_basics()
		_new()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("SB EDF", {"month": self.MONTH})

	def test_delete_draft_and_rebuild(self):
		first = edf.get_edf(self.MONTH)
		inv = first["lines"][0]["invoice"]
		edf.save_edf(self.MONTH, {"form_no": "F9"}, [{"invoice": inv, "remarks": "keep?"}])
		edf.delete_draft(self.MONTH)
		self.assertFalse(frappe.db.exists("SB EDF", {"month": self.MONTH}))
		fresh = edf.get_edf(self.MONTH)
		self.assertEqual(fresh["form_no"], "")
		self.assertNotEqual(next(l for l in fresh["lines"] if l["invoice"] == inv)["remarks"], "keep?")

	def test_filed_cannot_be_deleted(self):
		edf.get_edf(self.MONTH)
		edf.mark_filed(self.MONTH, "R")
		with self.assertRaises(frappe.ValidationError):
			edf.delete_draft(self.MONTH)

	def test_nothing_to_delete(self):
		with self.assertRaises(frappe.ValidationError):
			edf.delete_draft("2019-01")

	def test_manager_only(self):
		edf.get_edf(self.MONTH)
		frappe.set_user(make_user("edfdel.user@example.com", "SupaBill User"))
		with self.assertRaises(frappe.PermissionError):
			edf.delete_draft(self.MONTH)
