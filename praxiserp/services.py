"""Service log: created when a direct invoice is approved, plus due reminders."""

import frappe
from frappe.utils import add_days, today


def on_invoice_submit(doc, method=None):
	for it in doc.items:
		if not it.get("praxis_log_service"):
			continue
		name = (it.description or it.item_name or "").strip()[:140]
		if not name or frappe.db.exists("Service Log", {"invoice": doc.name, "service_name": name}):
			continue
		frappe.get_doc(
			{
				"doctype": "Service Log",
				"service_name": name,
				"supplier": doc.supplier,
				"invoice": doc.name,
				"service_date": doc.bill_date or doc.posting_date,
				"amount": it.amount,
				"next_due_date": it.get("praxis_next_due") or None,
			}
		).insert(ignore_permissions=True)


def on_invoice_cancel(doc, method=None):
	for n in frappe.get_all("Service Log", filters={"invoice": doc.name}, pluck="name"):
		frappe.delete_doc("Service Log", n, ignore_permissions=True, force=True)


def _recipients(roles):
	users = frappe.get_all("Has Role", filters={"role": ["in", roles], "parenttype": "User"}, pluck="parent")
	return [u for u in set(users) if u not in ("Administrator", "Guest") and frappe.db.get_value("User", u, "enabled")]


def send_due_reminders():
	"""Daily: e-mail Procurement about services due within 7 days or overdue."""
	rows = frappe.get_all(
		"Service Log",
		filters=[["next_due_date", "is", "set"], ["next_due_date", "<=", add_days(today(), 7)]],
		fields=["name", "service_name", "supplier", "service_date", "next_due_date"],
		order_by="next_due_date asc",
	)
	due = []
	for r in rows:
		renewed = frappe.db.exists(
			"Service Log",
			{"supplier": r.supplier, "service_name": r.service_name, "service_date": [">", r.service_date]},
		)
		if not renewed:
			due.append(r)
	recipients = _recipients(["Purchase Manager", "Purchase User"])
	if not due or not recipients:
		return
	lines = "".join(
		f"<li>{frappe.utils.escape_html(d.service_name)} ({frappe.utils.escape_html(d.supplier or '')}): due {d.next_due_date}</li>"
		for d in due
	)
	frappe.sendmail(
		recipients=recipients,
		subject=f"{len(due)} service(s) due or overdue",
		message=f"<p>These services need booking:</p><ul>{lines}</ul>"
		f'<p><a href="{frappe.utils.get_url()}/praxis#/services">Open the service log</a></p>',
	)
