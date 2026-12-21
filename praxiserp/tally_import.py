"""Import supplier and expense ledger NAMES from Tally into ERPNext.

Reads from Tally only (see tally.py). Writes only to ERPNext.
"""
import json

import frappe

from praxiserp import tally, verify

GROUP = "Imported from Tally"


def _set_status(state, **kw):
	kw["state"] = state
	kw["at"] = frappe.utils.now()
	frappe.db.set_single_value("Tally Settings", "import_status", json.dumps(kw))
	frappe.db.commit()


def _company():
	import erpnext

	return erpnext.get_default_company()


def _ensure_group():
	if not frappe.db.exists("Supplier Group", GROUP):
		frappe.get_doc(
			{
				"doctype": "Supplier Group",
				"supplier_group_name": GROUP,
				"parent_supplier_group": "All Supplier Groups",
				"is_group": 0,
			}
		).insert(ignore_permissions=True)


def _parent_account(company, group_name):
	return frappe.db.get_value("Account", {"company": company, "account_name": group_name, "is_group": 1}, "name")


def run_import(groups, expenses):
	s = frappe.get_single("Tally Settings")
	try:
		_set_status("running", message="Reading from Tally", done=0, total=0)
		ledgers, tgroups = tally.fetch_all(s.tally_host, s.tally_port, s.tally_company)
		wanted = set(groups or [])
		sups = [l for l in ledgers if l["parent"] in wanted]
		exp_names = set(expenses or [])
		exps = [l for l in ledgers if l["name"] in exp_names]
		total = len(sups) + len(exps)
		made_s = made_e = skipped = 0
		errors = []
		done = 0

		_ensure_group()
		have = {(n or "").strip().lower() for n in frappe.get_all("Supplier", pluck="supplier_name")}
		company = _company()
		sup_has_tally = frappe.get_meta("Supplier").has_field("praxis_tally_ledger")

		for l in sups:
			done += 1
			nm = tally.clean_name(l["name"])[:140]
			if not nm or nm.lower() in have:
				skipped += 1
				continue
			try:
				d = frappe.new_doc("Supplier")
				d.supplier_name = nm
				d.supplier_group = GROUP
				d.supplier_type = "Company"
				if sup_has_tally:
					d.praxis_tally_ledger = l["name"]
				if l["pan"] and not verify.check_pan(l["pan"]):
					d.praxis_pan = verify.clean(l["pan"])
				if l["gstin"] and not verify.check_gstin(l["gstin"]):
					d.praxis_gstin = verify.clean(l["gstin"])
				d.tax_id = d.get("praxis_gstin") or d.get("praxis_pan") or None
				d.insert(ignore_permissions=True)
				have.add(nm.lower())
				made_s += 1
				frappe.db.commit()
			except Exception as e:
				frappe.db.rollback()
				if len(errors) < 15:
					errors.append("%s: %s" % (nm, str(e)[:120]))
			if done % 25 == 0:
				_set_status("running", message="Importing suppliers", done=done, total=total)

		for l in exps:
			done += 1
			nm = tally.clean_name(l["name"])[:140]
			if frappe.db.exists("Account", {"company": company, "account_name": nm}):
				skipped += 1
				continue
			parent = _parent_account(company, l["parent"]) or _parent_account(company, "Indirect Expenses")
			if not parent:
				if len(errors) < 15:
					errors.append("%s: no parent account %s in ERPNext" % (nm, l["parent"]))
				continue
			try:
				a = frappe.new_doc("Account")
				a.account_name = nm
				a.company = company
				a.parent_account = parent
				a.is_group = 0
				a.root_type = "Expense"
				if frappe.get_meta("Account").has_field("praxis_tally_ledger"):
					a.praxis_tally_ledger = l["name"]
				a.insert(ignore_permissions=True)
				made_e += 1
				frappe.db.commit()
			except Exception as e:
				frappe.db.rollback()
				if len(errors) < 15:
					errors.append("%s: %s" % (nm, str(e)[:120]))
		_set_status(
			"done", suppliers=made_s, expenses=made_e, skipped=skipped, errors=errors, done=total, total=total,
			message="Finished",
		)
	except Exception as e:
		frappe.db.rollback()
		_set_status("failed", message=str(e)[:300])
