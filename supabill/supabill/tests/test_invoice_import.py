import frappe
from frappe.tests import IntegrationTestCase

from supabill.api import invoice_import as api
from supabill.api.output import render_docx, render_pdf
from supabill.supabill import invoice_import as ii
from supabill.supabill.tests.fixtures import make_user, payload, setup_basics

HEAD = ii.template_csv().strip()
P = "IMP" + frappe.generate_hash(length=4).upper() + "/"  # Data Import commits, so numbers are unique per run


def _csv(*rows: dict) -> bytes:
	labels = HEAD.split(",")
	fields = [dict((l, f) for f, l in ii.COLUMNS)[l] for l in labels]
	out = [HEAD]
	for r in rows:
		out.append(",".join('"' + str(r.get(f, "")).replace('"', '""') + '"' for f in fields))
	return ("\n".join(out) + "\n").encode()


def _upload(content: bytes, name: str) -> str:
	return frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content}).insert().file_url


ROW = {"invoice_date": "15/04/2026", "client": "Acme Test", "currency": "USD", "amount": "1,000.00",
	"tax_treatment": "Export under LUT", "wallet": "Test Wallet", "description": "Old work", "sac_code": "998313",
	"cbic_rate": "85.5", "received_inr": "85000", "payment_status": "Received", "wallet_reference": "W-1"}


class TestInvoiceImport(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		setup_basics()

	@classmethod
	def tearDownClass(cls):
		# Data Import commits its rows, so remove what this run created
		frappe.set_user("Administrator")
		for name in frappe.get_all("SB Invoice", filters={"name": ("like", P + "%")}, pluck="name"):
			doc = frappe.get_doc("SB Invoice", name)
			if doc.docstatus == 1:
				doc.cancel()
			frappe.delete_doc("SB Invoice", name, force=True, ignore_permissions=True)
		for c in frappe.get_all("SB Client", filters={"name": ("like", "%" + P + "%")}, pluck="name"):
			frappe.delete_doc("SB Client", c, force=True, ignore_permissions=True)
		frappe.db.delete("SB Invoice Import", {"invoice_number": ("like", P + "%")})
		frappe.db.commit()
		super().tearDownClass()

	def tearDown(self):
		frappe.set_user("Administrator")

	def _run(self, rows):
		out = api.run_import(rows)
		return out, api.import_status(out["data_import"]) if out["data_import"] else None

	def test_template_matches_staging_doctype(self):
		meta = frappe.get_meta("SB Invoice Import")
		self.assertEqual(HEAD.split(","), [meta.get_field(f).label for f, _l in ii.TEMPLATE_COLUMNS])

	def test_values(self):
		self.assertEqual(ii.parse_amount("$1,972.42"), 1972.42)
		self.assertEqual(ii.parse_amount("(25.00)"), -25)
		self.assertEqual(str(ii.parse_date("01/02/2026")), "2026-02-01", "numeric dates are day first")
		self.assertEqual(str(ii.parse_date("Oct 9, 2026")), "2026-10-09")

	def test_create_keeps_number_counter_and_flags(self):
		nxt = frappe.db.get_single_value("SupaBill Settings", "next_invoice_number")
		url = _upload(_csv({**ROW, "invoice_number": P + "101"}), "i.csv")
		rev = api.review_csv(url)
		r = rev["rows"][0]
		self.assertEqual((r["status"], r["action"], r["client"], r["wallet"], r["errors"]), ("new", "create", "Acme Test", "Test Wallet", []))
		out, st = self._run(rev["rows"])
		self.assertEqual((st["status"], st["created"]), ("Success", 1))
		inv = frappe.get_doc("SB Invoice", P + "101")
		self.assertEqual((inv.docstatus, inv.imported, str(inv.invoice_date), inv.grand_total, inv.cbic_rate, inv.amount_inr),
			(1, 1, "2026-04-15", 1000, 85.5, 85500))
		self.assertEqual((inv.received_inr, inv.payment_status, inv.wallet_reference), (85000, "Received", "W-1"))
		self.assertEqual(frappe.db.get_single_value("SupaBill Settings", "next_invoice_number"), nxt)

	def test_existing_number_update_skip_renumber(self):
		name = frappe.get_doc("SB Invoice", frappe.get_all("SB Invoice", filters={"docstatus": 1}, pluck="name", limit=1)[0]).name
		before = frappe.get_doc("SB Invoice", name)
		rows = ii.review(ii.read_csv(_csv({**ROW, "invoice_number": name, "received_inr": "", "wallet_reference": "NEW-REF"},
			{**ROW, "invoice_number": name}, {**ROW, "invoice_number": name})))["rows"]
		self.assertEqual([r["action"] for r in rows], ["skip", "skip", "skip"], "an existing number defaults to Skip")
		rows[0]["action"] = "update"
		self.assertTrue(all(any("more than once" in e for e in r["errors"]) for r in rows))
		rows[2].update(action="renumber", invoice_number=P + "102")
		out, st = self._run(rows)
		self.assertEqual((st["updated"], st["created"], out["skipped"]), (1, 1, 1), st)
		after = frappe.get_doc("SB Invoice", name)
		self.assertEqual(after.wallet_reference, "NEW-REF")
		self.assertEqual(after.received_inr, before.received_inr, "blank cells keep current values")
		self.assertEqual(after.grand_total, before.grand_total, "update never touches invoice content")
		self.assertTrue(frappe.db.exists("SB Invoice", P + "102"))

	def test_unresolved_clash_refused(self):
		name = frappe.get_all("SB Invoice", filters={"docstatus": 1}, pluck="name", limit=1)[0]
		rows = ii.review(ii.read_csv(_csv({**ROW, "invoice_number": name})))["rows"]
		rows[0]["action"] = "create"
		with self.assertRaises(frappe.ValidationError):
			api.run_import(rows)

	def test_new_client_created_on_request(self):
		client = "Imported " + P
		rows = ii.review(ii.read_csv(_csv({**ROW, "invoice_number": P + "103", "client": client,
			"client_address": "1 Road, Pune", "client_country": "India"})))["rows"]
		self.assertTrue(rows[0]["new_client"])
		self.assertEqual(rows[0]["client"], "")
		out, st = self._run(rows)
		self.assertEqual(st["created"], 1, st)
		self.assertEqual(frappe.db.get_value("SB Client", client, "country"), "India")

	def test_review_errors(self):
		rows = ii.review(ii.read_csv(_csv({"invoice_number": "X1", "client": "Acme Test", "wallet": "Nope"})))["rows"]
		text = " ".join(rows[0]["errors"])
		for word in ("date", "Amount", "Currency", "wallet"):
			self.assertIn(word, text)

	def test_supabill_pdf_and_docx_roundtrip(self):
		from supabill.api import invoice
		name = invoice.create_invoice(payload(client_request_id=frappe.generate_hash()))["name"]
		doc = frappe.get_doc("SB Invoice", name)
		for ext, render in (("pdf", render_pdf), ("docx", render_docx)):
			v = ii.extract(ii.document_text(render(doc), "a." + ext))["values"]
			self.assertEqual((v["invoice_number"], v["invoice_date"], v["currency"], float(v["amount"]), v["client"]),
				(name, str(doc.invoice_date), "USD", doc.grand_total, doc.client_name), ext)
			self.assertEqual(v["tax_treatment"], "Export under LUT")
		self.assertEqual(ii.match_wallet("", v["bank_details"], ii._wallets()), "Test Wallet")

	def test_files_import_attaches_original_and_downloads_it(self):
		from supabill.api import invoice
		from supabill.api.output import download
		name = invoice.create_invoice(payload(client_request_id=frappe.generate_hash()))["name"]
		pdf = render_pdf(frappe.get_doc("SB Invoice", name))
		url = _upload(pdf, "old.pdf")
		rev = api.review_files([url])
		r = rev["rows"][0]
		self.assertEqual((r["status"], r["action"]), ("exists", "skip"))
		r.update(action="renumber", invoice_number=P + "104")
		out, st = self._run([r])
		self.assertEqual(st["created"], 1, st)
		inv = frappe.get_doc("SB Invoice", P + "104")
		self.assertEqual(inv.original_file, url)
		self.assertTrue(inv.bank_details.startswith("Account Number: 123") or "Account Number" in inv.bank_details)
		download(P + "104", "pdf")
		self.assertEqual(frappe.local.response.filecontent[:4], b"%PDF")
		self.assertTrue(frappe.local.response.filename.startswith("old"))

	def test_other_layout_keywords(self):
		text = """ACME CONSULTING LLC
Invoice #: INV-2041
Date of issue: March 3, 2026
Payment due: April 2, 2026
Bill To:
Globex Corporation
42 Elm Street
Springfield, IL 62701, USA
Description Qty Rate Amount
1 Data migration services 1 2,400.00 2,400.00
Subtotal: $2,400.00
Total: USD 2,400.00
Wire instructions
Account Name: Acme Consulting LLC
Account Number: 9876543210
SWIFT/BIC: CHASUS33"""
		v = ii.extract(text)["values"]
		self.assertEqual((v["invoice_number"], v["invoice_date"], v["due_date"], v["currency"], v["amount"]),
			("INV-2041", "2026-03-03", "2026-04-02", "USD", "2400.00"))
		self.assertEqual((v["client"], v["client_country"], v["description"]), ("Globex Corporation", "United States", "Data migration services"))
		self.assertIn("Account Number: 9876543210", v["bank_details"])

	def test_unreadable_file_reported_not_imported(self):
		url = _upload(b"plain text", "notes.txt")
		rev = api.review_files([url])
		self.assertEqual((rev["rows"], len(rev["unread"])), ([], 1))
		self.assertFalse(frappe.db.exists("File", {"file_url": url}))

	def test_manager_only(self):
		frappe.set_user(make_user("ii.user@example.com", "SupaBill User"))
		for fn, arg in ((api.review_csv, "/private/files/x.csv"), (api.review_files, ["/private/files/x.pdf"]), (api.run_import, [{"action": "skip"}])):
			with self.assertRaises(frappe.PermissionError):
				fn(arg)

	# ---- the file shape that failed on staging (30 Nov): old 33-column template, "$1,972.42",
	# day-first dates, new clients without address, SAC typos
	USER_FILE = """Invoice Number,If Invoice Exists,Invoice Date,Due Date,Client,Create Client If Missing,Client Address,Client Country,Client Email,Attention,Currency,Amount Before Tax,Tax Treatment,Total As Printed,Description,SAC Code,HSN Code,Purpose Code,Wallet,Project,Milestone,Billing Period,CBIC Rate,Wallet Reference,Upwork Invoice,Upwork Account Holder,Received (INR),Bank Charges ($),Bank Charges (Rs),Payment Status,Invoice Status,IRM Number,EDPMS Status
{p}023,,09-10-2026,09-10-2026,Matrix {p},,,,,,USD," $1,972.42 ",," $1,972.42 ",Technical Services,988313,,P0802,Test Wallet,,,Oct-26,96.2,,,,,,,,,,
{p}024,,15-10-2026,15-10-2026,Madli {p},,,,,,USD," $1,118.00 ",," $1,118.00 ",Technical Services,988313,,P0802,Test Wallet,,,Oct-26,94.6,,,,,,,,,,
{p}026,,31-10-2026,31-10-2026,Investor's {p},,,,,,USD," $4,200.00 ",," $4,200.00 ",Accounting Services,982222,,P1005,test wallet,,,Oct-26,94.36,,,,,,,,,,
"""

	def test_user_file_review(self):
		if not frappe.db.exists("SB Tax Code", "SAC-998313"):
			frappe.get_doc({"doctype": "SB Tax Code", "code_type": "SAC", "code": "998313", "description": "IT consulting"}).insert()
		rev = ii.review(ii.read_csv(("\ufeff" + self.USER_FILE.format(p=P + "R")).encode()))  # own clients: the import test creates P ones
		self.assertEqual(set(rev["ignored_columns"]), {"If Invoice Exists", "Create Client If Missing", "HSN Code", "Upwork Invoice",
			"Upwork Account Holder", "Invoice Status", "IRM Number", "EDPMS Status"})
		r = rev["rows"][0]
		self.assertEqual((r["values"]["invoice_date"], r["values"]["due_date"], r["values"]["amount"], r["values"]["cbic_rate"], r["summary"]["total"]),
			("2026-10-09", "2026-10-09", "1972.42", "96.2", 1972.42))
		self.assertEqual(rev["rows"][2]["wallet"], "Test Wallet", "wallet name matched without case")
		for row in rev["rows"]:
			self.assertTrue(any("needs an address" in e for e in row["errors"]), ("errors", row["errors"]))
			self.assertTrue(any("SAC code" in w for w in row["warnings"]), ("warnings", row["invoice_number"], row["warnings"]))
			self.assertFalse(any("not a number" in e or "not a date" in e for e in row["errors"]))

	def test_user_file_imports_after_fix(self):
		rows = ii.review(ii.read_csv(self.USER_FILE.format(p=P).encode()))["rows"]
		with self.assertRaises(frappe.ValidationError, msg="no address: refused at import too"):
			api.run_import(rows)
		rows[0]["client"] = "Acme Test"  # pick an existing client (has an address)
		for r in rows[1:]:
			r["values"]["client_address"] = "1 Lane, Austin, TX"  # or fill the address
		out, st = self._run(rows)
		self.assertEqual((st["status"], st["created"], st["failed"]), ("Success", 3, []), st)
		inv = frappe.get_doc("SB Invoice", P + "026")
		self.assertEqual((inv.grand_total, inv.cbic_rate, str(inv.invoice_date), inv.billing_period, inv.purpose_code, inv.docstatus),
			(4200, 94.36, "2026-10-31", "Oct-26", "P1005", 1))
		listed = [x.name for x in frappe.get_list("SB Invoice", filters={"name": ("like", P + "%"), "docstatus": 1})]
		self.assertIn(P + "023", listed, "imported invoices show in the register query")

	def test_blocked_data_import_is_reported(self):
		import json
		di = frappe.get_doc({"doctype": "Data Import", "reference_doctype": "SB Invoice Import",
			"import_type": "Insert New Records", "status": "Pending",
			"template_warnings": json.dumps([{"row": 2, "field": {"label": "Amount Before Tax"}, "message": "<b>x</b> is not a valid number"}])})
		di.flags.ignore_mandatory = True
		di.insert(ignore_permissions=True)
		di.db_set({"status": "Pending", "template_warnings": di.template_warnings or json.dumps(
			[{"row": 2, "field": {"label": "Amount Before Tax"}, "message": "<b>x</b> is not a valid number"}])})
		st = api.import_status(di.name)
		self.assertEqual((st["finished"], st["blocked"], st["created"]), (True, True, 0))
		self.assertEqual(st["failed"][0], {"rows": [2], "message": "Amount Before Tax: x is not a valid number"})

	def test_values_normalised_for_data_import(self):
		rows = ii.review(ii.read_csv(_csv({**ROW, "invoice_number": P + "105", "amount": "$ 2,500.50", "cbic_rate": " 86.1234 ",
			"received_inr": "2,10,000", "due_date": "30/04/2026"})))["rows"]
		v = rows[0]["values"]
		self.assertEqual((v["amount"], v["cbic_rate"], v["received_inr"], v["due_date"]), ("2500.50", "86.1234", "210000.00", "2026-04-30"))
		out, st = self._run(rows)
		self.assertEqual(st["created"], 1, st)
		inv = frappe.get_doc("SB Invoice", P + "105")
		self.assertEqual((inv.grand_total, inv.received_inr, inv.payment_terms_days), (2500.5, 210000, 15))

	def test_more_review_errors(self):
		rows = ii.review(ii.read_csv(_csv(
			{**ROW, "invoice_number": P + "201", "due_date": "01/04/2026"},
			{**ROW, "invoice_number": P + "202", "cbic_rate": "abc"},
			{**ROW, "invoice_number": P + "203", "currency": "CHF", "cbic_rate": ""},
			{**ROW, "invoice_number": P + "204", "payment_status": "paid"},
			{**ROW, "invoice_number": P + "205", "tax_treatment": "VAT"})))["rows"]
		msgs = [" ".join(r["errors"]) for r in rows]
		self.assertIn("before the invoice date", msgs[0])
		self.assertIn("is not a number", msgs[1])
		self.assertIn("No CBIC rate", msgs[2])
		self.assertIn("Payment status", msgs[3])
		self.assertIn("Tax treatment", msgs[4])

	def test_recheck_applies_review_fixes(self):
		rows = ii.review(ii.read_csv(self.USER_FILE.format(p=P + "X").encode()))["rows"]
		r = rows[0]
		self.assertTrue(any("needs an address" in e for e in r["errors"]))
		out = api.recheck({"row": r["row"], "invoice_number": r["invoice_number"], "values": r["values"],
			"edits": {"client_address": "700 Canal St, Stamford, CT", "cbic_rate": "$ 96.25", "invoice_number": "ignored"}})
		self.assertEqual(out["errors"], [])
		self.assertEqual((out["values"]["client_address"], out["values"]["cbic_rate"]), ("700 Canal St, Stamford, CT", "96.25"))
		bad = api.recheck({"row": 2, "invoice_number": r["invoice_number"], "values": r["values"], "edits": {"invoice_date": "not a date"}})
		self.assertTrue(any("date" in e for e in bad["errors"]))
