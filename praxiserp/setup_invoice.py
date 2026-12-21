"""One-time (idempotent) setup for the direct-invoice approval flow.

Runs after every migrate. Creates roles, permissions, the Purchase Invoice
workflow and the e-mail notifications, only if they do not exist yet.
"""

import traceback

import frappe
from frappe.permissions import add_permission, update_permission_property

PI = "Purchase Invoice"
WF_NAME = "Invoice Approval"
SUBMITTERS = ["Requester", "Purchase User", "Accounts User", "Accounts Manager"]


def setup():
	for fn in (_roles, _permissions, _custom_fields, _purpose_free, _workflow, _ack_flow, _notifications, _ack_notifications, _branding, _requester_access):
		try:
			fn()
		except Exception:
			print(f"praxiserp setup step failed: {fn.__name__}")
			traceback.print_exc()
	frappe.db.commit()


def _roles():
	for name in ("Invoice Approver", "Requester", "Department Manager", "Director"):
		if not frappe.db.exists("Role", name):
			frappe.get_doc({"doctype": "Role", "role_name": name, "desk_access": 1}).insert(ignore_permissions=True)


def _grant(doctype, role, ptypes):
	add_permission(doctype, role, 0)
	for p in ptypes:
		update_permission_property(doctype, role, 0, p, 1)


def _permissions():
	# Staff who raise things see only what they created.
	_grant(PI, "Requester", ["read", "write", "create", "print"])
	update_permission_property(PI, "Requester", 0, "if_owner", 1)
	_grant(PI, "Invoice Approver", ["read", "write", "submit", "print"])
	_grant("Material Request", "Requester", ["read", "write", "create"])
	update_permission_property("Material Request", "Requester", 0, "if_owner", 1)
	# Every role that can raise a request may edit its own drafts.
	for role in ("Purchase User", "Purchase Manager", "Accounts User", "Accounts Manager", "Department Manager"):
		try:
			_grant("Material Request", role, ["read", "write", "create"])
		except Exception:
			pass
	# The Director approves invoices (approving submits them) and can read requests.
	_grant(PI, "Director", ["read", "write", "submit", "print"])
	_grant("Material Request", "Director", ["read"])
	# Department heads approve requests: approving submits the document.
	_grant("Material Request", "Department Manager", ["read", "write", "submit"])


def _custom_fields():
	from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

	def f(name, label, ft="Data", after=None, **kw):
		d = {"fieldname": name, "label": label, "fieldtype": ft}
		if after:
			d["insert_after"] = after
		d.update(kw)
		return d

	create_custom_fields(
		{
			"Supplier": [
				f("praxis_sec", "Praxis vendor details", "Section Break", "supplier_group"),
				f("praxis_contact_person", "Contact person"),
				f("praxis_mobile", "Mobile number"),
				f("praxis_email", "Contact email"),
				f("praxis_address", "Address", "Small Text"),
				f("praxis_city", "City"),
				f("praxis_state", "State"),
				f("praxis_pincode", "PIN code"),
				f("praxis_pan", "PAN"),
				f("praxis_gstin", "GSTIN"),
				f("praxis_aadhaar_masked", "Aadhaar (last 4 only)", read_only=1, hidden=1),
				f("praxis_bank_holder", "Bank account holder"),
				f("praxis_bank_name", "Bank name"),
				f("praxis_account_no", "Bank account number"),
				f("praxis_ifsc", "IFSC"),
				f("praxis_msme_sec", "MSME registration", "Section Break", "praxis_ifsc"),
				f("praxis_msme", "Registered under MSME", "Select", "praxis_msme_sec", options="No\nYes\nInformation Awaited", default="No"),
				f("praxis_msme_no", "Udyam registration number", "Data", "praxis_msme", depends_on='eval:doc.praxis_msme=="Yes"'),
				f("praxis_verified", "Verified for payment", "Check", read_only=1),
				f("praxis_verified_by", "Verified by", read_only=1),
				f("praxis_verified_on", "Verified on", "Date", read_only=1),
				f("praxis_verify_notes", "Verification notes", "Small Text"),
				f("praxis_tally_ledger", "Tally ledger name", "Data", "praxis_verify_notes", read_only=1),
			],
			"Material Request": [
				f("praxis_chk_sec", "Pre-procurement checklist", "Section Break", "schedule_date"),
				f("praxis_payment_type", "Payment type", "Select", options="\nAdvance\nImmediate\nAfter service", allow_on_submit=1),
				f("praxis_work_status", "Work status", "Select", options="\nComplete\nPending\nQuality check", allow_on_submit=1),
				f("praxis_price_checked", "Price verified with other vendor", "Check", allow_on_submit=1),
				f("praxis_price_note", "Price comparison details", "Small Text", allow_on_submit=1),
				f("praxis_warranty", "Warranty / support", allow_on_submit=1),
				f("praxis_responsible", "Responsible person", allow_on_submit=1),
				f("praxis_chk_remarks", "Checklist remarks", "Small Text", allow_on_submit=1),
			],
			"Account": [
				f("praxis_tally_ledger", "Tally ledger name", "Data", "account_name", read_only=1),
			],
			"Payment Entry": [
				f("praxis_tally_status", "Tally sync", "Select", "reference_no", options="Not synced\nSynced\nFailed", default="Not synced", read_only=1, no_copy=1),
				f("praxis_tally_ref", "Tally voucher ref", read_only=1, no_copy=1),
			],
			"Purchase Invoice": [
				f("praxis_tally_status", "Tally sync", "Select", "bill_no", options="Not synced\nSynced\nFailed", default="Not synced", read_only=1, no_copy=1),
				f("praxis_tally_ref", "Tally voucher ref", read_only=1, no_copy=1),
				f("praxis_ack_sec", "Acknowledgement before payment", "Section Break", "remarks"),
				f("praxis_owner", "Owner of the work or product", "Link", "praxis_ack_sec", options="User", no_copy=1),
				f("praxis_pay_type", "Payment type", "Select", "praxis_owner", options="\nAdvance\nImmediate\nAfter service"),
				f("praxis_work_done", "Work status", "Select", "praxis_pay_type", options="\nComplete\nPending", no_copy=1),
				f("praxis_satisfaction", "Satisfaction", "Select", "praxis_work_done", options="\nBad\nAverage\nGood\nGreat", no_copy=1),
				f("praxis_ack_note", "Description", "Small Text", "praxis_satisfaction", no_copy=1),
				f("praxis_ack_by", "Checked by", "Link", "praxis_ack_note", options="User", read_only=1, no_copy=1),
				f("praxis_ack_on", "Checked on", "Datetime", "praxis_ack_by", read_only=1, no_copy=1),
			],
			"Purchase Invoice Item": [
				{
					"fieldname": "praxis_log_service",
					"label": "Log as service",
					"fieldtype": "Check",
					"insert_after": "description",
				},
				{
					"fieldname": "praxis_next_due",
					"label": "Next service due",
					"fieldtype": "Date",
					"insert_after": "praxis_log_service",
				},
			]
		}
	)


def _state(name, style):
	if not frappe.db.exists("Workflow State", name):
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": name, "style": style}).insert(
			ignore_permissions=True
		)


def _action(name):
	if not frappe.db.exists("Workflow Action Master", name):
		frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": name}).insert(
			ignore_permissions=True
		)


def _workflow():
	if frappe.db.exists("Workflow", WF_NAME):
		return
	for n, s in (
		("Draft", "Inverse"),
		("Pending Approval", "Warning"),
		("Awaiting Payment", "Info"),
		("Paid", "Success"),
		("Rejected", "Danger"),
	):
		_state(n, s)
	for a in ("Submit for Approval", "Approve", "Reject", "Revise", "Mark as Paid"):
		_action(a)

	states = [
		("Draft", "0", "Requester"),
		("Draft", "0", "Purchase User"),
		("Draft", "0", "Accounts User"),
		("Pending Approval", "0", "Invoice Approver"),
		("Awaiting Payment", "1", "Accounts Manager"),
		("Awaiting Payment", "1", "Accounts User"),
		("Paid", "1", "Accounts Manager"),
		("Rejected", "0", "Requester"),
		("Rejected", "0", "Purchase User"),
		("Rejected", "0", "Accounts User"),
	]
	transitions = []
	for r in SUBMITTERS:
		transitions.append(("Draft", "Submit for Approval", "Pending Approval", r, 1, ""))
		transitions.append(("Rejected", "Revise", "Draft", r, 1, ""))
	transitions.append(("Pending Approval", "Approve", "Awaiting Payment", "Invoice Approver", 0, ""))
	transitions.append(("Pending Approval", "Reject", "Rejected", "Invoice Approver", 0, ""))
	for r in ("Accounts User", "Accounts Manager"):
		transitions.append(("Awaiting Payment", "Mark as Paid", "Paid", r, 1, "doc.outstanding_amount <= 0.01"))

	frappe.get_doc(
		{
			"doctype": "Workflow",
			"workflow_name": WF_NAME,
			"document_type": PI,
			"is_active": 1,
			"workflow_state_field": "workflow_state",
			"send_email_alert": 0,
			"states": [{"state": s, "doc_status": d, "allow_edit": r} for s, d, r in states],
			"transitions": [
				{
					"state": s,
					"action": a,
					"next_state": n,
					"allowed": r,
					"allow_self_approval": sa,
					"condition": c,
				}
				for s, a, n, r, sa, c in transitions
			],
		}
	).insert(ignore_permissions=True)


BODY = """<p>Hello,</p>
<p>Invoice <b>{{ doc.name }}</b> from <b>{{ doc.supplier_name or doc.supplier }}</b>
for <b>{{ doc.get_formatted("grand_total") }}</b> is now: <b>%(label)s</b>.</p>
<p>Supplier bill no: {{ doc.bill_no or "-" }}<br>Bill date: {{ doc.bill_date or "-" }}<br>
Entered by: {{ frappe.utils.get_fullname(doc.owner) }}</p>
<p><a href="{{ frappe.utils.get_url() }}/praxis#/invoices/{{ doc.name }}">Open the invoice</a></p>
<p>Praxis ERP</p>"""


def _notify(name, state, subject, label, roles, to_owner=True):
	if frappe.db.exists("Notification", name):
		return
	recipients = [{"receiver_by_role": r} for r in roles]
	if to_owner:
		recipients.append({"receiver_by_document_field": "owner"})
	frappe.get_doc(
		{
			"doctype": "Notification",
			"name": name,
			"subject": subject,
			"document_type": PI,
			"event": "Value Change",
			"value_changed": "workflow_state",
			"condition": f'doc.workflow_state == "{state}"',
			"channel": "Email",
			"enabled": 1,
			"message_type": "HTML",
			"message": BODY % {"label": label},
			"recipients": recipients,
		}
	).insert(ignore_permissions=True)


def _notifications():
	_notify(
		"Invoice: waiting for approval",
		"Pending Approval",
		"Invoice {{ doc.name }} needs your approval",
		"waiting for approval",
		["Invoice Approver"],
	)
	_notify(
		"Invoice: approved, awaiting payment",
		"Awaiting Payment",
		"Invoice {{ doc.name }} approved: payment due",
		"approved and awaiting payment",
		["Accounts User", "Accounts Manager"],
	)
	_notify(
		"Invoice: rejected",
		"Rejected",
		"Invoice {{ doc.name }} was rejected",
		"rejected",
		[],
	)
	_notify(
		"Invoice: paid",
		"Paid",
		"Invoice {{ doc.name }} has been paid",
		"paid",
		["Invoice Approver"],
	)


def _purpose_free():
	"""Make Purpose / Justification a plain optional text box with no rules."""
	dt = "Material Request"
	meta = frappe.get_meta(dt)
	fn = None
	for fld in meta.fields:
		if fld.fieldname == "material_request_type":
			continue
		if (fld.label or "").strip().lower() in ("purpose / justification", "justification"):
			fn = fld.fieldname
			break
	if not fn:
		from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

		create_custom_fields(
			{dt: [{"fieldname": "praxis_purpose", "label": "Purpose / Justification", "fieldtype": "Small Text", "insert_after": "schedule_date"}]}
		)
		return
	cf = frappe.db.get_value("Custom Field", {"dt": dt, "fieldname": fn}, "name")
	if cf:
		doc = frappe.get_doc("Custom Field", cf)
		doc.fieldtype = "Small Text"
		doc.reqd = 0
		doc.options = ""
		doc.default = ""
		doc.save(ignore_permissions=True)
	frappe.db.delete("Property Setter", {"doc_type": dt, "field_name": fn, "property": ["in", ["reqd", "options", "fieldtype"]]})
	frappe.clear_cache(doctype=dt)


def _branding():
	"""Praxis name, logo and favicon on the ERP (login page, emails, desk)."""
	logo = "/assets/praxiserp/images/praxis-logo-dark.png"
	fav = "/assets/praxiserp/images/praxis-favicon.png"
	for dt, field, value in (
		("Website Settings", "app_name", "Praxis ERP"),
		("Website Settings", "app_logo", logo),
		("Website Settings", "favicon", fav),
		("Navbar Settings", "app_logo", logo),
		("System Settings", "app_name", "Praxis ERP"),
	):
		try:
			frappe.db.set_single_value(dt, field, value)
		except Exception:
			print(f"praxiserp branding skipped: {dt}.{field}")


def _requester_access():
	"""Everyone with the Requester role can raise requests and invoices, and sees only their own.
	They need to be able to pick items, suppliers, accounts and so on from the forms."""
	for dt, ptypes in (
		("Item", ["read", "select"]),
		("Item Group", ["read", "select"]),
		("Supplier", ["select"]),
		("Account", ["select"]),
		("Warehouse", ["select"]),
		("Company", ["select"]),
		("Cost Center", ["select"]),
		("Department", ["select"]),
		("UOM", ["select"]),
		("Purchase Taxes and Charges Template", ["select"]),
		("Supplier Group", ["select"]),
	):
		try:
			_grant(dt, "Requester", ptypes)
		except Exception:
			print(f"praxiserp requester access skipped: {dt}")

	# The request workflow must let every staff role that raises requests (not only Requesters)
	# edit their own draft and send it for approval.
	staff_roles = ("Requester", "Purchase User", "Purchase Manager", "Accounts User", "Accounts Manager", "Department Manager")
	for wf in frappe.get_all("Workflow", filters={"document_type": "Material Request", "is_active": 1}, pluck="name"):
		doc = frappe.get_doc("Workflow", wf)
		changed = False
		have = {(t.state, t.action, t.allowed) for t in doc.transitions}
		for t in list(doc.transitions):
			if t.action != "Submit for Approval":
				continue
			for role in staff_roles:
				if (t.state, t.action, role) in have:
					continue
				doc.append(
					"transitions",
					{
						"state": t.state,
						"action": t.action,
						"next_state": t.next_state,
						"allowed": role,
						"allow_self_approval": 1,
						"condition": t.condition,
					},
				)
				have.add((t.state, t.action, role))
				changed = True
		editors = {}
		for st in doc.states:
			editors.setdefault(st.state, set()).add(st.allow_edit)
		for st in list(doc.states):
			if st.state not in ("Draft", "Rejected"):
				continue
			for role in staff_roles:
				if role in editors[st.state]:
					continue
				doc.append("states", {"state": st.state, "doc_status": st.doc_status, "allow_edit": role})
				editors[st.state].add(role)
				changed = True
		# A rejected request can be corrected and sent again: Rejected -> Draft ("Revise").
		state_names = {st.state for st in doc.states}
		if "Rejected" in state_names and "Draft" in state_names:
			have = {(x.state, x.action, x.allowed) for x in doc.transitions}
			for role in staff_roles:
				if ("Rejected", "Revise", role) in have:
					continue
				doc.append(
					"transitions",
					{"state": "Rejected", "action": "Revise", "next_state": "Draft", "allowed": role, "allow_self_approval": 1},
				)
				changed = True
		if changed:
			if not frappe.db.exists("Workflow Action Master", "Revise"):
				frappe.get_doc({"doctype": "Workflow Action Master", "workflow_action_name": "Revise"}).insert(ignore_permissions=True)
			doc.save(ignore_permissions=True)


ACK_ROLES = [
	"Requester", "Purchase User", "Purchase Manager", "Accounts User", "Accounts Manager",
	"Department Manager", "Invoice Approver", "Director", "System Manager",
]


def _ack_flow():
	"""Invoice route: Draft, Pending Acknowledgement (owner of the work), Pending Approval (Director),
	Awaiting Payment (Accounts verifies and pays), Paid. Safe to run again."""
	_state("Pending Acknowledgement", "Warning")
	_action("Confirm for Payment")
	if not frappe.db.exists("Workflow", WF_NAME):
		return
	wf = frappe.get_doc("Workflow", WF_NAME)
	changed = False

	# Submitting now goes to the owner for acknowledgement first.
	for t in wf.transitions:
		if t.action == "Submit for Approval" and t.next_state == "Pending Approval":
			t.next_state = "Pending Acknowledgement"
			changed = True

	have = {(t.state, t.action, t.allowed) for t in wf.transitions}

	def add(state, action, nxt, role, self_ok):
		nonlocal changed
		if (state, action, role) in have:
			return
		wf.append(
			"transitions",
			{"state": state, "action": action, "next_state": nxt, "allowed": role, "allow_self_approval": self_ok},
		)
		have.add((state, action, role))
		changed = True

	for r in ACK_ROLES:
		add("Pending Acknowledgement", "Confirm for Payment", "Pending Approval", r, 1)
		add("Pending Acknowledgement", "Reject", "Rejected", r, 1)

	# The Director, not the Invoice Approver, approves at the next step.
	for t in [t for t in wf.transitions if t.state == "Pending Approval" and t.allowed == "Invoice Approver"]:
		wf.remove(t)
		changed = True
	for act, nxt in (("Approve", "Awaiting Payment"), ("Reject", "Rejected")):
		add("Pending Approval", act, nxt, "Director", 0)
		add("Pending Approval", act, nxt, "System Manager", 1)

	if not any(st.state == "Pending Acknowledgement" for st in wf.states):
		wf.append("states", {"state": "Pending Acknowledgement", "doc_status": "0", "allow_edit": "Requester"})
		changed = True
	for st in wf.states:
		if st.state == "Pending Approval" and st.allow_edit == "Invoice Approver":
			st.allow_edit = "Director"
			changed = True
	if changed:
		wf.save(ignore_permissions=True)


def _ack_notifications():
	"""Owner is emailed to acknowledge; the Director is emailed to approve."""
	name = "Invoice: waiting for approval"
	if frappe.db.exists("Notification", name):
		n = frappe.get_doc("Notification", name)
		n.subject = "Invoice {{ doc.name }} needs Director approval"
		n.set("recipients", [{"receiver_by_role": "Director"}, {"receiver_by_document_field": "owner"}])
		n.save(ignore_permissions=True)
	name = "Invoice: waiting for acknowledgement"
	if not frappe.db.exists("Notification", name):
		frappe.get_doc(
			{
				"doctype": "Notification",
				"name": name,
				"subject": "Invoice {{ doc.name }}: please confirm the work is done",
				"document_type": PI,
				"event": "Value Change",
				"value_changed": "workflow_state",
				"condition": 'doc.workflow_state == "Pending Acknowledgement"',
				"channel": "Email",
				"enabled": 1,
				"message_type": "HTML",
				"message": BODY % {"label": "waiting for you to confirm that the work or product is received and satisfactory"},
				"recipients": [{"receiver_by_document_field": "praxis_owner"}, {"receiver_by_document_field": "owner"}],
			}
		).insert(ignore_permissions=True)
