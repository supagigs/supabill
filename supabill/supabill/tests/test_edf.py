import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_months, getdate

from supabill.api import edf, invoice
from supabill.supabill.tests.fixtures import make_user, payload, setup_basics

MONTH = "2026-11"


class TestEDF(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_basics()
		cls.inv = invoice.create_invoice(payload(client_request_id=frappe.generate_hash()))["name"]
		cls.gst = invoice.create_invoice(payload(client_request_id=frappe.generate_hash(), tax_treatment="IGST 18%"))["name"]

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("SB EDF", {"month": MONTH})

	def test_due_and_realise_dates(self):
		self.assertEqual(str(edf.due_date(MONTH)), "2026-12-30")
		doc = frappe.get_doc("SB Invoice", self.inv)
		self.assertEqual(getdate(doc.realise_by), getdate(add_months(doc.invoice_date, 9)))

	def test_draft_includes_only_export_invoices(self):
		d = edf.get_edf(MONTH)
		names = [l["invoice"] for l in d["lines"]]
		self.assertIn(self.inv, names)
		self.assertNotIn(self.gst, names)
		line = next(l for l in d["lines"] if l["invoice"] == self.inv)
		self.assertEqual(line["net_realisable_value"], line["amount"])
		self.assertEqual(line["country"], "United States")
		self.assertTrue(d["total_in_words"])

	def test_edits_survive_refresh_and_are_validated(self):
		edf.get_edf(MONTH)
		edf.save_edf(MONTH, {"form_no": "F1"}, [{"invoice": self.inv, "remarks": "Hello", "net_realisable_value": 900}])
		d = edf.get_edf(MONTH)
		line = next(l for l in d["lines"] if l["invoice"] == self.inv)
		self.assertEqual((line["remarks"], line["net_realisable_value"], d["form_no"]), ("Hello", 900, "F1"))
		with self.assertRaises(frappe.ValidationError):
			edf.save_edf(MONTH, {}, [{"invoice": self.inv, "net_realisable_value": 999999}])

	def test_file_freezes_and_reopen(self):
		edf.get_edf(MONTH)
		d = edf.mark_filed(MONTH, "REF-9")
		self.assertEqual(d["status"], "Filed")
		self.assertEqual(frappe.db.get_value("SB Invoice", self.inv, "edf"), f"EDF-{MONTH}")
		with self.assertRaises(frappe.ValidationError):
			edf.save_edf(MONTH, {}, [{"invoice": self.inv, "remarks": "x"}])
		edf.save_edf(MONTH, {"form_no": "F2"})  # form no. may still be added
		d = edf.reopen(MONTH)
		self.assertEqual(d["status"], "Draft")
		self.assertFalse(frappe.db.get_value("SB Invoice", self.inv, "edf"))

	def test_user_cannot_file(self):
		edf.get_edf(MONTH)
		frappe.set_user(make_user("edf.user@example.com", "SupaBill User"))
		self.assertTrue(edf.get_edf(MONTH)["lines"])
		with self.assertRaises(frappe.PermissionError):
			edf.mark_filed(MONTH)

	def test_outsider_blocked(self):
		frappe.set_user(make_user("edf.nobody@example.com"))
		with self.assertRaises(frappe.PermissionError):
			edf.list_months()

	def test_pdf_and_csv(self):
		html = edf.render_html(MONTH)
		self.assertIn("Export Declaration Form", html)
		self.assertIn(self.inv, html)
		edf.download(MONTH, "csv")
		self.assertIn(b"Net Realisable value", frappe.local.response.filecontent)

	def test_html_is_escaped(self):
		edf.get_edf(MONTH)
		edf.save_edf(MONTH, {}, [{"invoice": self.inv, "remarks": "<script>x</script>"}])
		self.assertNotIn("<script>x", edf.render_html(MONTH))

	def test_realisation_close(self):
		r = edf.update_realisation(self.inv, {"irm_number": " IRM1 ", "edpms_status": "Closed"})
		self.assertEqual((r["irm_number"], r["edpms_status"]), ("IRM1", "Closed"))
		self.assertTrue(r["realised_on"])
		rows = edf.realisation()["rows"]
		self.assertNotIn(self.inv, [x["name"] for x in rows])
		self.assertIn(self.inv, [x["name"] for x in edf.realisation(show_closed=1)["rows"]])
		r = edf.update_realisation(self.inv, {"edpms_status": "Open"})
		self.assertIsNone(r["realised_on"])
		with self.assertRaises(frappe.ValidationError):
			edf.update_realisation(self.inv, {"received_inr": 5})

	def test_bad_month(self):
		with self.assertRaises(frappe.ValidationError):
			edf.get_edf("2026-13")


class TestEDFSampleParity(IntegrationTestCase):
	"""Behaviour aligned with the reference EDF tool (30 Nov 2026)."""
	MONTH = "2026-11"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_basics()
		cls.a = invoice.create_invoice(payload(client_request_id=frappe.generate_hash(), invoice_date="2026-11-03"))["name"]
		cls.b = invoice.create_invoice(payload(client_request_id=frappe.generate_hash(), invoice_date="2026-11-20"))["name"]

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.delete("SB EDF", {"month": self.MONTH})
		frappe.db.set_single_value("SupaBill Settings", "exporter_type", "Company / firm / LLP")

	def test_realise_by_latest_invoice_and_manual_override(self):
		d = edf.get_edf(self.MONTH)
		latest = max(l["invoice_date"] for l in d["lines"])
		self.assertEqual(d["realise_by"], str(add_months(latest, 9)))
		d = edf.save_edf(self.MONTH, {"realise_by": "2027-06-30"})
		self.assertEqual((d["realise_by"], d["realise_by_manual"]), ("2027-06-30", 1))
		self.assertEqual(edf.get_edf(self.MONTH)["realise_by"], "2027-06-30", "kept after refresh")
		d = edf.save_edf(self.MONTH, {"realise_by": ""})
		self.assertEqual((d["realise_by"], d["realise_by_manual"]), (str(add_months(latest, 9)), 0))

	def test_description_auto_and_manual(self):
		d = edf.get_edf(self.MONTH)
		self.assertTrue(d["services_description"])
		d = edf.save_edf(self.MONTH, {"services_description": "Software consultancy"})
		self.assertEqual((d["services_description"], d["description_manual"]), ("Software consultancy", 1))
		d = edf.save_edf(self.MONTH, {"services_description": ""})
		self.assertEqual(d["description_manual"], 0)
		self.assertTrue(d["services_description"])

	def test_realisation_mode_and_declaration_date(self):
		edf.get_edf(self.MONTH)
		with self.assertRaises(frappe.ValidationError):
			edf.save_edf(self.MONTH, {"realisation_mode": "Cash"})
		d = edf.save_edf(self.MONTH, {"realisation_mode": "L/C", "declaration_date": "2026-12-02"})
		self.assertEqual((d["realisation_mode"], d["declaration_date"]), ("L/C", "2026-12-02"))
		html = edf.render_html(self.MONTH)
		self.assertIn("02-12-2026", html)
		self.assertIn("Name of the AD and AD code, in case of LC/BG: <span class=\"v\">", html)

	def test_we_and_i_wording(self):
		edf.get_edf(self.MONTH)
		self.assertIn("<s>I</s>/We hereby declare", edf.render_html(self.MONTH))
		frappe.db.set_single_value("SupaBill Settings", "exporter_type", "Individual / proprietor")
		frappe.clear_document_cache("SupaBill Settings", "SupaBill Settings")
		self.assertIn("I/<s>We</s> hereby declare", edf.render_html(self.MONTH))

	def test_layout_parts(self):
		edf.get_edf(self.MONTH)
		html = edf.render_html(self.MONTH)
		for part in ("Details of Invoice", "Stamp &amp; Signature of Authorised Dealer", "page-break-before", "Strike out whichever",
				"Not Applicable", "<b>Total</b>"):
			self.assertIn(part, html)
		self.assertNotIn("&lt;span", html, "N/A markup is not escaped")

	def test_identifier_checks(self):
		st = {"pan": "ABCDE1234", "iec": "12345", "gstin": "27ABCDE1234F1Z4", "ad_code": "IDFB0040101"}
		msgs = " ".join(edf.field_problems(st))
		for word in ("PAN", "IEC", "GSTIN", "AD code"):
			self.assertIn(word, msgs)
		self.assertTrue(edf.gstin_ok("27AAPFU0939F1ZV"))
		self.assertEqual(edf.field_problems({"pan": "ABCDE1234F", "iec": "ABCDE1234F", "gstin": "27AAPFU0939F1ZV", "ad_code": "0510005"}), [])

	def test_sac_and_net_checks(self):
		edf.get_edf(self.MONTH)
		frappe.db.set_value("SB Invoice Item", {"parent": self.a}, "sac_code", "988313")
		d = edf.get_edf(self.MONTH)
		self.assertTrue(any("SAC code 988313" in m for m in d["missing"]), d["missing"])

	def test_letter_email_ics(self):
		edf.get_edf(self.MONTH)
		letter = edf.render_letter(self.MONTH)
		self.assertIn("Submission of Export Declaration Form", letter)
		self.assertIn(self.a, letter)
		text = edf.get_email_text(self.MONTH)
		self.assertIn("Subject: Export Declaration Form (EDF) for export of services, November 2026", text)
		self.assertIn(self.b, text)
		due = edf.ics_due(self.MONTH).decode()
		self.assertIn("DTSTART;VALUE=DATE:20261230", due)
		self.assertIn("RRULE:FREQ=MONTHLY;BYMONTHDAY=5", edf.ics_monthly().decode())
		for fmt in ("letter", "ics_due", "ics_monthly"):
			edf.download(self.MONTH, fmt)
			self.assertTrue(frappe.local.response.filecontent)
