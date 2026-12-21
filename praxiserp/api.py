"""Server-side data for the Praxis procurement dashboard and mobile approvals.

All reads go through frappe.get_list, so User Permissions (for example the
department restriction on managers) are respected.
"""

import frappe
from frappe.model.workflow import apply_workflow
from frappe.utils import add_days, date_diff, flt, getdate, today

MR = "Material Request"
PENDING = "Pending Manager Approval"


def _count(doctype, filters):
	"""Count what the signed-in user may see; 0 when they have no access to the doctype."""
	try:
		return len(frappe.get_list(doctype, filters=filters, pluck="name", limit_page_length=0))
	except frappe.PermissionError:
		return 0


def _safe_list(*args, **kwargs):
	"""get_list that returns [] instead of failing when the user has no access."""
	try:
		return frappe.get_list(*args, **kwargs)
	except frappe.PermissionError:
		return []


def _fiscal_range():
	try:
		from erpnext.accounts.utils import get_fiscal_year

		fy = get_fiscal_year(today(), as_dict=True)
		return getdate(fy.year_start_date), getdate(fy.year_end_date), fy.name
	except Exception:
		d = getdate(today())
		y = d.year if d.month >= 4 else d.year - 1
		return getdate(f"{y}-04-01"), getdate(f"{y + 1}-03-31"), f"{y}-{y + 1}"


def _field(meta, *labels):
	"""Find a field by label (custom fields get generated names)."""
	for f in meta.fields:
		if f.fieldname == "material_request_type":  # ERPNext's own "Purpose" (Purchase, Transfer...): never ours
			continue
		if (f.label or "").strip().lower() in labels:
			return f.fieldname
	return None


CHK = {
	"payment_type": "praxis_payment_type", "work_status": "praxis_work_status", "price_checked": "praxis_price_checked",
	"price_note": "praxis_price_note", "warranty": "praxis_warranty", "responsible": "praxis_responsible",
	"remarks": "praxis_chk_remarks",
}
CHK_CHOICES = {"payment_type": ("Advance", "Immediate", "After service"), "work_status": ("Complete", "Pending", "Quality check")}
PURCHASE_ROLES = {"Purchase Manager", "Purchase User", "System Manager"}


def _chk_ready():
	return frappe.get_meta(MR).has_field("praxis_payment_type")


def _checklist(doc):
	if not _chk_ready():
		return None
	d = {k: (doc.get(f) or "") for k, f in CHK.items()}
	d["price_checked"] = 1 if doc.get("praxis_price_checked") else 0
	d["done"] = 1 if (d["payment_type"] and d["work_status"] and d["price_checked"] and d["warranty"] and d["responsible"]) else 0
	return d


def _apply_checklist(doc, d):
	if not _chk_ready() or not d:
		return
	for k, f in CHK.items():
		if k not in d:
			continue
		v = d.get(k)
		if k == "price_checked":
			v = 1 if frappe.utils.cint(v) else 0
		else:
			v = (v or "").strip()
			if k in CHK_CHOICES and v and v not in CHK_CHOICES[k]:
				frappe.throw("%s must be one of: %s" % (k.replace("_", " ").title(), ", ".join(CHK_CHOICES[k])))
		doc.set(f, v)


def _chk_editable(doc):
	state = doc.get("workflow_state") or ("Approved" if doc.docstatus == 1 else "Draft")
	if state in ("Draft", "Pending Manager Approval"):
		return True
	return bool(set(frappe.get_roles()) & PURCHASE_ROLES)


def _mr_rows(filters, limit=20, order="creation asc"):
	"""Material Requests with requester name, first item and total amount."""
	meta = frappe.get_meta(MR)
	fields = ["name", "owner", "creation", "workflow_state", "status", "docstatus", "schedule_date"]
	dept_field = _field(meta, "department")
	if dept_field and dept_field not in fields:
		fields.append(dept_field)
	rows = frappe.get_list(MR, filters=filters, fields=fields, order_by=order, limit_page_length=limit)
	out = []
	for r in rows:
		items = frappe.get_all(
			"Material Request Item",
			filters={"parent": r.name},
			fields=["item_name", "qty", "amount"],
			order_by="idx asc",
		)
		what = items[0].item_name if items else ""
		if len(items) > 1:
			what += f" and {len(items) - 1} more"
		out.append(
			{
				"name": r.name,
				"by": frappe.get_cached_value("User", r.owner, "full_name") or r.owner,
				"dept": (r.get(dept_field) if dept_field else "") or "",
				"what": what,
				"amount": sum((i.amount or 0) for i in items),
				"age": date_diff(today(), getdate(r.creation)),
				"state": r.workflow_state or ("Approved" if r.docstatus == 1 else "Draft"),
				"status": r.status,
				"date": str(getdate(r.creation)),
				"required_by": str(r.schedule_date or ""),
			}
		)
	return out


@frappe.whitelist()
def get_dashboard():
	start, end, fy_name = _fiscal_range()
	in_year = ["between", [start, end]]

	mrs = _safe_list(
		MR,
		filters={"docstatus": ["<", 2], "creation": in_year},
		fields=["name", "workflow_state", "status", "docstatus", "creation"],
		limit_page_length=0,
	)
	statuses = {"Draft": 0, "Waiting for approval": 0, "Approved": 0, "Ordered or closed": 0, "Rejected": 0}
	for m in mrs:
		ws = m.workflow_state or ("Approved" if m.docstatus == 1 else "Draft")
		if ws == PENDING:
			statuses["Waiting for approval"] += 1
		elif ws == "Rejected":
			statuses["Rejected"] += 1
		elif ws == "Approved" or m.docstatus == 1:
			if m.status in ("Ordered", "Received", "Transferred", "Issued", "Partially Received"):
				statuses["Ordered or closed"] += 1
			else:
				statuses["Approved"] += 1
		else:
			statuses["Draft"] += 1

	pending = _mr_rows({"workflow_state": PENDING}, limit=8)
	waiting_total = statuses["Waiting for approval"]

	pis = _safe_list(
		"Purchase Invoice",
		filters={"docstatus": 1, "posting_date": in_year},
		fields=["posting_date", "base_grand_total", "outstanding_amount", "due_date"],
		limit_page_length=0,
	)
	spend = sum(p.base_grand_total or 0 for p in pis)

	monthly = []
	cur = start
	today_d = getdate(today())
	while cur <= end and cur <= today_d:
		total = sum(
			(p.base_grand_total or 0)
			for p in pis
			if getdate(p.posting_date).year == cur.year and getdate(p.posting_date).month == cur.month
		)
		monthly.append({"label": cur.strftime("%b"), "amount": total})
		cur = getdate(f"{cur.year + (cur.month // 12)}-{(cur.month % 12) + 1:02d}-01")

	unpaid = _safe_list(
		"Purchase Invoice",
		filters={"docstatus": 1, "outstanding_amount": [">", 0]},
		fields=["outstanding_amount", "due_date"],
		limit_page_length=0,
	)
	unpaid_amount = sum(u.outstanding_amount or 0 for u in unpaid)
	overdue = len([u for u in unpaid if u.due_date and getdate(u.due_date) < today_d])

	open_po = _count(
		"Purchase Order",
		{"docstatus": 1, "status": ["in", ["To Receive and Bill", "To Bill", "To Receive"]]},
	)
	pos = _safe_list(
		"Purchase Order",
		filters={"docstatus": ["<", 2], "transaction_date": in_year},
		fields=["name", "base_grand_total"],
		limit_page_length=0,
	)
	po_value = sum(x.base_grand_total or 0 for x in pos)

	low_stock = []
	try:
		low_stock = frappe.db.sql(
			"""
			SELECT i.item_name AS name, SUM(b.actual_qty) AS qty
			FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code
			WHERE i.safety_stock > 0
			GROUP BY b.item_code, i.item_name, i.safety_stock
			HAVING SUM(b.actual_qty) <= i.safety_stock
			ORDER BY SUM(b.actual_qty) ASC LIMIT 5
			""",
			as_dict=True,
		)
	except Exception:
		low_stock = []

	return {
		"fiscal_year": fy_name,
		"kpis": {
			"total": len(mrs),
			"waiting": waiting_total,
			"oldest_wait": max([r["age"] for r in pending], default=0),
			"approved_awaiting_po": statuses["Approved"],
			"open_po": open_po,
			"approved_requests": statuses["Approved"] + statuses["Ordered or closed"],
			"po_count": len(pos),
			"po_value": po_value,
			"inv_approved_count": len(pis),
			"inv_approved_value": spend,
			"unpaid_amount": unpaid_amount,
			"unpaid_count": len(unpaid),
			"overdue_count": overdue,
			"spend": spend,
		},
		"monthly": monthly,
		"statuses": statuses,
		"waiting": pending,
		"services": _services_due(),
		"low_stock": low_stock,
	}


@frappe.whitelist()
def get_approvals(tab="waiting"):
	state = {"waiting": PENDING, "approved": "Approved", "rejected": "Rejected"}.get(tab, PENDING)
	return {
		"rows": _mr_rows({"workflow_state": state}, limit=30),
		"waiting_total": _count(MR, {"workflow_state": PENDING}),
	}


@frappe.whitelist()
def act(name, action, reason=None):
	if action not in ("Approve", "Reject"):
		frappe.throw("Unknown action")
	doc = frappe.get_doc(MR, name)
	doc.check_permission("read")
	if reason:
		doc.add_comment("Comment", reason)
	apply_workflow(doc, action)
	return {"name": name, "state": doc.workflow_state}


@frappe.whitelist()
def me():
	return {
		"user": frappe.session.user,
		"full_name": frappe.get_cached_value("User", frappe.session.user, "full_name"),
		"roles": frappe.get_roles(),
	}


@frappe.whitelist()
def get_requests():
	return _mr_rows({"docstatus": ["<", 2]}, limit=200, order="creation desc")


@frappe.whitelist()
def get_request(name):
	doc = frappe.get_doc(MR, name)
	doc.check_permission("read")
	meta = frappe.get_meta(MR)
	dept_field = _field(meta, "department")
	purpose_field = _field(meta, "purpose / justification", "justification")

	actions = []
	try:
		from frappe.model.workflow import get_transitions

		actions = list(dict.fromkeys(t.action for t in get_transitions(doc)))
	except Exception:
		actions = []

	activity = [
		{
			"what": "Created as draft",
			"who": frappe.get_cached_value("User", doc.owner, "full_name") or doc.owner,
			"when": str(doc.creation)[:16],
		}
	]
	for c in frappe.get_all(
		"Comment",
		filters={"reference_doctype": MR, "reference_name": name, "comment_type": ["in", ["Comment", "Workflow"]]},
		fields=["comment_type", "content", "owner", "creation"],
		order_by="creation asc",
	):
		activity.append(
			{
				"what": frappe.utils.strip_html(c.content or "") or c.comment_type,
				"who": frappe.get_cached_value("User", c.owner, "full_name") or c.owner,
				"when": str(c.creation)[:16],
			}
		)
	activity.reverse()

	return {
		"name": doc.name,
		"state": doc.workflow_state or ("Approved" if doc.docstatus == 1 else "Draft"),
		"status": doc.status,
		"by": frappe.get_cached_value("User", doc.owner, "full_name") or doc.owner,
		"dept": (doc.get(dept_field) if dept_field else "") or "",
		"date": str(doc.transaction_date or ""),
		"required_by": str(doc.schedule_date or ""),
		"purpose": (doc.get(purpose_field) if purpose_field else "") or "",
		"items": [
			{"code": i.item_code, "name": i.item_name, "qty": i.qty, "uom": i.uom, "rate": i.rate, "amount": i.amount}
			for i in doc.items
		],
		"actions": actions,
		"activity": activity,
		"checklist": _checklist(doc),
		"can_edit": 1 if (doc.docstatus == 0 and (doc.get("workflow_state") or "Draft") in ("Draft", "Rejected") and frappe.has_permission(MR, "write", doc)) else 0,
		"can_edit_checklist": 1 if (_chk_ready() and _chk_editable(doc) and frappe.has_permission(MR, "write", doc)) else 0,
	}


@frappe.whitelist()
def update_checklist(name, data):
	doc = frappe.get_doc(MR, name)
	doc.check_permission("write")
	if not _chk_editable(doc):
		frappe.throw("The checklist can no longer be changed at this stage. Ask Procurement.")
	_apply_checklist(doc, frappe.parse_json(data))
	doc.save()
	doc.add_comment("Comment", "Pre-procurement checklist updated")
	return _checklist(doc)


@frappe.whitelist()
def get_departments():
	return frappe.get_all("Department", filters={"is_group": 0}, pluck="name", order_by="name asc")


@frappe.whitelist()
def search_items(txt=""):
	txt = (txt or "").strip()
	or_filters = None
	if txt:
		or_filters = [["name", "like", f"%{txt}%"], ["item_name", "like", f"%{txt}%"]]
	return frappe.get_all(
		"Item",
		filters={"disabled": 0, "is_purchase_item": 1},
		or_filters=or_filters,
		fields=["name", "item_name", "stock_uom", "is_stock_item", "last_purchase_rate"],
		order_by="item_name asc",
		limit_page_length=20,
	)


def _fill_request(doc, data, meta):
	"""Copy the form data onto a Material Request (used when creating and when editing a draft)."""
	doc.schedule_date = data.get("required_by") or add_days(today(), 7)

	dept_field = _field(meta, "department")
	if dept_field and data.get("department"):
		doc.set(dept_field, data["department"])
	purpose_field = _field(meta, "purpose / justification", "justification")
	if purpose_field:
		doc.set(purpose_field, data.get("purpose") or "")

	_apply_checklist(doc, data.get("checklist"))
	doc.set("items", [])

	for it in data.get("items") or []:
		if not it.get("item_code"):
			continue
		item = frappe.get_cached_doc("Item", it["item_code"])
		doc.append(
			"items",
			{
				"item_code": item.name,
				"item_name": item.item_name,
				"description": item.description or item.item_name,
				"uom": item.stock_uom,
				"stock_uom": item.stock_uom,
				"conversion_factor": 1,
				"qty": frappe.utils.flt(it.get("qty")) or 1,
				"rate": frappe.utils.flt(it.get("rate")),
				"schedule_date": doc.schedule_date,
			},
		)
	if not doc.items:
		frappe.throw("Add at least one item")


@frappe.whitelist()
def create_request(data):
	data = frappe.parse_json(data)
	meta = frappe.get_meta(MR)
	doc = frappe.new_doc(MR)
	doc.material_request_type = "Purchase"
	try:
		import erpnext

		doc.company = erpnext.get_default_company()
	except Exception:
		doc.company = (frappe.get_all("Company", pluck="name", limit_page_length=1) or [None])[0]
	doc.transaction_date = today()
	_fill_request(doc, data, meta)
	doc.insert()
	if data.get("submit"):
		apply_workflow(doc, "Submit for Approval")
	return doc.name


@frappe.whitelist()
def update_request(name, data):
	"""Edit a saved draft (items, purpose, dates, checklist) and optionally send it for approval."""
	data = frappe.parse_json(data)
	doc = frappe.get_doc(MR, name)
	doc.check_permission("write")
	state = doc.get("workflow_state") or "Draft"
	if doc.docstatus != 0 or state not in ("Draft", "Rejected"):
		frappe.throw("Only a draft or a rejected request can be edited.")
	if state == "Rejected":
		apply_workflow(doc, "Revise")
		doc = frappe.get_doc(MR, name)
	_fill_request(doc, data, frappe.get_meta(MR))
	doc.save()
	if data.get("submit"):
		apply_workflow(doc, "Submit for Approval")
	return doc.name


@frappe.whitelist()
def do_action(name, action, reason=None):
	doc = frappe.get_doc(MR, name)
	doc.check_permission("read")
	if reason:
		doc.add_comment("Comment", reason)
	apply_workflow(doc, action)
	return {"name": name, "state": doc.workflow_state}


# ---------------------------------------------------------------- Phase 2

SUP_MAP = {
	"contact_person": "praxis_contact_person", "mobile": "praxis_mobile", "email": "praxis_email",
	"address": "praxis_address", "city": "praxis_city", "state": "praxis_state", "pincode": "praxis_pincode",
	"pan": "praxis_pan", "gstin": "praxis_gstin", "bank_holder": "praxis_bank_holder",
	"bank_name": "praxis_bank_name", "account_no": "praxis_account_no", "ifsc": "praxis_ifsc",
	"msme": "praxis_msme", "msme_no": "praxis_msme_no",
}
SUP_LOCK = ("praxis_pan", "praxis_gstin", "praxis_bank_holder", "praxis_account_no", "praxis_ifsc")
ACCOUNTS = ("Accounts User", "Accounts Manager", "System Manager")


def _sup_ready():
	return frappe.get_meta("Supplier").has_field("praxis_verified")


def _sup_dict(doc):
	d = {k: doc.get(v) or "" for k, v in SUP_MAP.items()}
	d["msme"] = d.get("msme") if d.get("msme") in ("Yes", "No", "Information Awaited") else "No"
	d.update(
		{
			"name": doc.name,
			"supplier_name": doc.supplier_name,
			"supplier_group": doc.supplier_group,
			"verified": 1 if doc.get("praxis_verified") else 0,
			"verified_by": doc.get("praxis_verified_by") or "",
			"verified_on": str(doc.get("praxis_verified_on") or ""),
			"verify_notes": doc.get("praxis_verify_notes") or "",
			"created_by": doc.owner,
		}
	)
	return d


@frappe.whitelist()
def get_suppliers():
	fields = ["name", "supplier_name", "supplier_group", "tax_id"]
	if _sup_ready():
		fields += ["praxis_verified", "praxis_mobile", "praxis_contact_person", "praxis_gstin", "praxis_pan", "praxis_city", "praxis_email"]
	# No cap: the Tally import alone brings in about 600 suppliers.
	return frappe.get_list("Supplier", filters={"disabled": 0}, fields=fields, order_by="supplier_name asc", limit_page_length=0)


@frappe.whitelist()
def get_supplier_groups():
	return frappe.get_all("Supplier Group", filters={"is_group": 0}, pluck="name", order_by="name asc")


@frappe.whitelist()
def get_supplier(name):
	doc = frappe.get_doc("Supplier", name)
	doc.check_permission("read")
	return _sup_dict(doc)


@frappe.whitelist()
def check_supplier_ids(data):
	from praxiserp import verify

	return verify.check_all(frappe.parse_json(data))


def _apply_supplier(doc, data):
	from praxiserp import verify

	data = frappe._dict(data)
	errors = verify.check_all(data)
	if errors:
		frappe.throw("<br>".join("%s: %s" % (k.replace("_", " ").title(), v) for k, v in errors.items()))
	before = {f: (doc.get(f) or "") for f in SUP_LOCK}
	for k, f in SUP_MAP.items():
		v = (data.get(k) or "").strip()
		if k in ("pan", "gstin", "ifsc"):
			v = verify.clean(v)
		doc.set(f, v)
	msme = (data.get("msme") or "").strip()
	if msme not in ("Yes", "No", "Information Awaited"):
		msme = "No"
	doc.set("praxis_msme", msme)
	doc.set("praxis_msme_no", verify.format_udyam(data.get("msme_no")) if msme == "Yes" else "")
	doc.tax_id = doc.get("praxis_gstin") or doc.get("praxis_pan") or None
	if doc.get("praxis_verified") and any((doc.get(f) or "") != before[f] for f in SUP_LOCK):
		doc.praxis_verified = 0
		doc.praxis_verified_by = None
		doc.praxis_verified_on = None
	return doc


@frappe.whitelist()
def get_supplier_files(name):
	doc = frappe.get_doc("Supplier", name)
	doc.check_permission("read")
	return [
		{
			"name": f.name, "file_name": f.file_name, "url": f.file_url,
			"when": str(f.creation)[:16],
			"by": frappe.get_cached_value("User", f.owner, "full_name") or f.owner,
		}
		for f in frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Supplier", "attached_to_name": name},
			fields=["name", "file_name", "file_url", "creation", "owner"],
			order_by="creation asc",
		)
	]


@frappe.whitelist()
def delete_supplier_file(file):
	f = frappe.get_doc("File", file)
	if f.attached_to_doctype != "Supplier":
		frappe.throw("Not a supplier attachment")
	frappe.get_doc("Supplier", f.attached_to_name).check_permission("write")
	if f.owner != frappe.session.user and "System Manager" not in frappe.get_roles():
		frappe.throw("Only the person who attached a file, or an administrator, can remove it")
	f.delete()
	return "ok"


@frappe.whitelist()
def create_supplier(data):
	data = frappe.parse_json(data)
	if not (data.get("supplier_name") or "").strip():
		frappe.throw("Supplier name is required")
	doc = frappe.new_doc("Supplier")
	doc.supplier_name = data.get("supplier_name").strip()
	doc.supplier_group = data.get("supplier_group")
	doc.supplier_type = "Company"
	_apply_supplier(doc, data)
	doc.insert()
	return doc.name


@frappe.whitelist()
def update_supplier(name, data):
	data = frappe.parse_json(data)
	doc = frappe.get_doc("Supplier", name)
	doc.check_permission("write")
	if data.get("supplier_group"):
		doc.supplier_group = data.get("supplier_group")
	_apply_supplier(doc, data)
	doc.save()
	return {"name": doc.name, "verified": 1 if doc.get("praxis_verified") else 0}


@frappe.whitelist()
def verify_supplier(name, notes=None):
	frappe.only_for(ACCOUNTS)
	doc = frappe.get_doc("Supplier", name)
	if doc.owner == frappe.session.user and "System Manager" not in frappe.get_roles():
		frappe.throw("The person who added a supplier cannot verify it. Ask another Accounts user.")
	need = []
	if not doc.get("praxis_pan"):
		need.append("PAN")
	for f, label in (("praxis_bank_holder", "account holder name"), ("praxis_account_no", "account number"), ("praxis_ifsc", "IFSC")):
		if not doc.get(f):
			need.append(label)
	if need:
		frappe.throw("Cannot verify yet. Missing: " + ", ".join(need))
	doc.praxis_verified = 1
	doc.praxis_verified_by = frappe.session.user
	doc.praxis_verified_on = today()
	doc.praxis_verify_notes = notes or ""
	doc.flags.ignore_permissions = True
	doc.save()
	return "verified"


@frappe.whitelist()
def unverify_supplier(name, notes=None):
	frappe.only_for(ACCOUNTS)
	doc = frappe.get_doc("Supplier", name)
	doc.praxis_verified = 0
	doc.praxis_verified_by = None
	doc.praxis_verified_on = None
	doc.praxis_verify_notes = notes or ""
	doc.flags.ignore_permissions = True
	doc.save()
	return "unverified"


@frappe.whitelist()
def get_items():
	return frappe.get_list(
		"Item",
		filters={"disabled": 0},
		fields=["name", "item_name", "item_group", "stock_uom", "is_stock_item", "safety_stock", "last_purchase_rate"],
		order_by="item_name asc",
		limit_page_length=1000,
	)


@frappe.whitelist()
def get_item_groups():
	return frappe.get_all("Item Group", filters={"is_group": 0}, pluck="name", order_by="name asc")


@frappe.whitelist()
def create_item(data):
	data = frappe.parse_json(data)
	doc = frappe.new_doc("Item")
	doc.item_code = data.get("item_code")
	doc.item_name = data.get("item_name") or data.get("item_code")
	doc.item_group = data.get("item_group")
	doc.stock_uom = data.get("stock_uom") or "Nos"
	doc.is_stock_item = 1 if frappe.utils.cint(data.get("is_stock_item")) else 0
	doc.is_purchase_item = 1
	doc.is_sales_item = 0
	if frappe.utils.flt(data.get("safety_stock")):
		doc.safety_stock = frappe.utils.flt(data.get("safety_stock"))
	doc.insert()
	return doc.name


@frappe.whitelist()
def get_purchase_orders():
	return frappe.get_list(
		"Purchase Order",
		filters={"docstatus": ["<", 2]},
		fields=[
			"name", "supplier", "supplier_name", "transaction_date", "schedule_date",
			"status", "docstatus", "grand_total", "per_received", "per_billed",
		],
		order_by="creation desc",
		limit_page_length=200,
	)


@frappe.whitelist()
def get_po_candidates():
	"""Approved requests that still need a purchase order."""
	return _mr_rows(
		{"docstatus": 1, "workflow_state": "Approved", "status": ["in", ["Pending", "Partially Ordered"]]},
		limit=100,
	)


@frappe.whitelist()
def create_po_from_request(request, supplier, rates=None):
	from erpnext.stock.doctype.material_request.material_request import make_purchase_order

	rates = frappe.parse_json(rates) if rates else {}
	mr_rates = {
		i.item_code: i.rate
		for i in frappe.get_all("Material Request Item", filters={"parent": request}, fields=["item_code", "rate"])
	}
	po = make_purchase_order(request)
	po.supplier = supplier
	po.run_method("set_missing_values")
	for it in po.items:
		rate = frappe.utils.flt(rates.get(it.item_code)) or frappe.utils.flt(mr_rates.get(it.item_code)) or it.rate
		it.rate = rate
	po.run_method("calculate_taxes_and_totals")
	po.insert()
	return po.name


def _tax_rate(tpl):
	rows = frappe.get_all(
		"Purchase Taxes and Charges",
		filters={"parent": tpl, "parenttype": "Purchase Taxes and Charges Template"},
		fields=["charge_type", "rate", "add_deduct_tax"],
	)
	return sum(flt(r.rate) for r in rows if r.charge_type == "On Net Total" and r.add_deduct_tax != "Deduct")


@frappe.whitelist()
def get_po_form_data():
	company = _company()
	sups = get_suppliers()
	return {
		"suppliers": sups,
		"items": frappe.get_list(
			"Item",
			filters={"disabled": 0, "is_purchase_item": 1},
			fields=["name", "item_name", "stock_uom", "is_stock_item", "last_purchase_rate"],
			order_by="item_name asc",
			limit_page_length=1000,
		),
		"taxes": [
			{"name": t, "rate": _tax_rate(t)}
			for t in frappe.get_all(
				"Purchase Taxes and Charges Template", filters={"company": company, "disabled": 0}, pluck="name"
			)
		],
		"warehouses": frappe.get_all(
			"Warehouse", filters={"company": company, "is_group": 0, "disabled": 0}, pluck="name", order_by="name asc"
		),
		"default_terms": "1. Delivery: within the required-by date, at our premises.\n2. Payment: within 30 days of receiving the correct invoice.\n3. Goods or services must match the specification above; we may reject non-conforming items.\n4. Quote this order number on every invoice and delivery challan.",
	}


@frappe.whitelist()
def create_direct_po(data):
	"""A purchase order with no material request behind it."""
	data = frappe.parse_json(data)
	if not data.get("supplier"):
		frappe.throw("Choose a supplier")
	lines = [l for l in (data.get("lines") or []) if l.get("item_code")]
	if not lines:
		frappe.throw("Add at least one item")
	po = frappe.new_doc("Purchase Order")
	po.supplier = data.get("supplier")
	po.company = _company()
	po.transaction_date = data.get("date") or today()
	po.schedule_date = data.get("required_by") or add_days(today(), 7)
	if data.get("warehouse"):
		po.set_warehouse = data.get("warehouse")
	po.terms = data.get("terms") or ""
	for l in lines:
		qty = flt(l.get("qty")) or 1
		price = flt(l.get("rate"))
		if price <= 0:
			frappe.throw("Enter a rate for %s" % l.get("item_code"))
		disc = flt(l.get("disc"))
		if disc < 0 or disc > 100:
			frappe.throw("Discount for %s must be between 0 and 100" % l.get("item_code"))
		row = po.append(
			"items",
			{
				"item_code": l.get("item_code"),
				"qty": qty,
				"schedule_date": po.schedule_date,
				"price_list_rate": price,
				"rate": price,
				"discount_percentage": disc,
			},
		)
		if l.get("description"):
			row.description = l.get("description")
	po.run_method("set_missing_values")
	for row, l in zip(po.items, lines):
		if l.get("description"):
			row.description = l.get("description")
	if data.get("tax_template"):
		po.taxes_and_charges = data.get("tax_template")
		from erpnext.controllers.accounts_controller import get_taxes_and_charges

		for t in get_taxes_and_charges("Purchase Taxes and Charges Template", data.get("tax_template")) or []:
			po.append("taxes", t)
	po.run_method("calculate_taxes_and_totals")
	po.insert()
	return po.name


@frappe.whitelist()
def get_purchase_order(name):
	doc = frappe.get_doc("Purchase Order", name)
	doc.check_permission("read")
	s = {}
	verified = 1
	try:
		sd = frappe.get_doc("Supplier", doc.supplier)
		s = _sup_dict(sd)
		verified = s.get("verified", 0) if _sup_ready() else 1
	except Exception:
		pass
	req = next((i.material_request for i in doc.items if i.material_request), "")
	chk = None
	if req:
		try:
			chk = _checklist(frappe.get_doc(MR, req))
		except Exception:
			chk = None
	return {
		"checklist": chk,
		"name": doc.name,
		"supplier": doc.supplier_name or doc.supplier,
		"supplier_id": doc.supplier,
		"supplier_info": s,
		"supplier_verified": verified,
		"date": str(doc.transaction_date or ""),
		"required_by": str(doc.schedule_date or ""),
		"status": doc.status,
		"docstatus": doc.docstatus,
		"request": req,
		"by": frappe.utils.get_fullname(doc.owner),
		"net_total": doc.net_total,
		"tax_total": doc.total_taxes_and_charges,
		"total": doc.grand_total,
		"terms": frappe.utils.strip_html(doc.terms or "").strip(),
		"taxes": [{"desc": t.description, "amount": t.tax_amount} for t in doc.taxes],
		"items": [
			{
				"code": i.item_code, "name": i.item_name, "desc": frappe.utils.strip_html(i.description or "").strip(),
				"qty": i.qty, "uom": i.uom, "price": i.price_list_rate or i.rate, "disc": i.discount_percentage or 0,
				"rate": i.rate, "amount": i.amount,
			}
			for i in doc.items
		],
	}


@frappe.whitelist()
def po_pdf(name):
	from praxiserp.po_print import render_pdf

	frappe.local.response.filename = "%s.pdf" % name
	frappe.local.response.filecontent = render_pdf(name)
	frappe.local.response.type = "pdf"


@frappe.whitelist()
def submit_purchase_order(name):
	doc = frappe.get_doc("Purchase Order", name)
	doc.check_permission("submit")
	doc.submit()
	return doc.status


@frappe.whitelist()
def get_stock():
	if not frappe.has_permission("Item", "read"):
		frappe.throw("You do not have access to inventory")
	return frappe.db.sql(
		"""
		SELECT b.item_code AS code, i.item_name AS name, b.warehouse, b.actual_qty AS qty,
			i.stock_uom AS uom, b.stock_value AS value, i.safety_stock
		FROM `tabBin` b JOIN `tabItem` i ON i.name = b.item_code
		WHERE b.actual_qty != 0
		ORDER BY i.item_name
		""",
		as_dict=True,
	)


# ---------------------------------------------------------------- Invoices

PI = "Purchase Invoice"
PAID_FLOW_STATES = ("Draft", "Pending Approval", "Awaiting Payment", "Paid", "Rejected")


def _company():
	try:
		import erpnext

		return erpnext.get_default_company()
	except Exception:
		return (frappe.get_all("Company", pluck="name", limit_page_length=1) or [None])[0]


def _inv_state(r):
	if r.get("workflow_state"):
		return r.get("workflow_state")
	if r.get("docstatus") == 1:
		return "Paid" if frappe.utils.flt(r.get("outstanding_amount")) <= 0.01 else "Awaiting Payment"
	return "Draft"


def _attachments(name):
	return [
		{
			"name": f.name,
			"file_name": f.file_name,
			"url": f.file_url,
			"size": f.file_size,
			"when": str(f.creation)[:16],
			"by": frappe.get_cached_value("User", f.owner, "full_name") or f.owner,
		}
		for f in frappe.get_all(
			"File",
			filters={"attached_to_doctype": PI, "attached_to_name": name},
			fields=["name", "file_name", "file_url", "file_size", "creation", "owner"],
			order_by="creation asc",
		)
	]


@frappe.whitelist()
def get_users():
	"""Staff who can be named as the owner of the work or product."""
	return frappe.get_all(
		"User",
		filters={"enabled": 1, "user_type": "System User", "name": ["not in", ["Administrator", "Guest"]]},
		fields=["name", "full_name"],
		order_by="full_name asc",
		limit_page_length=0,
	)


@frappe.whitelist()
def get_invoice_form_data():
	company = _company()
	return {
		"users": get_users(),
		"suppliers": frappe.get_all(
			"Supplier", filters={"disabled": 0}, fields=["name", "supplier_name"], order_by="supplier_name asc"
		),
		"accounts": frappe.get_all(
			"Account",
			filters={"company": company, "root_type": "Expense", "is_group": 0, "disabled": 0},
			pluck="name",
			order_by="name asc",
		),
		"tax_templates": frappe.get_all(
			"Purchase Taxes and Charges Template",
			filters={"company": company, "disabled": 0},
			pluck="name",
			order_by="name asc",
		),
		"warehouses": frappe.get_all(
			"Warehouse", filters={"company": company, "is_group": 0, "disabled": 0}, pluck="name", order_by="name asc"
		),
		"stock_items": frappe.get_all(
			"Item",
			filters={"disabled": 0, "is_stock_item": 1, "is_purchase_item": 1},
			fields=["name", "item_name", "last_purchase_rate"],
			order_by="item_name asc",
			limit_page_length=500,
		),
	}


@frappe.whitelist()
def get_invoices():
	rows = frappe.get_list(
		PI,
		filters={"docstatus": ["<", 2]},
		fields=[
			"name", "supplier", "supplier_name", "bill_no", "bill_date", "posting_date",
			"grand_total", "outstanding_amount", "workflow_state", "docstatus", "owner",
		],
		order_by="creation desc",
		limit_page_length=300,
	)
	for r in rows:
		r["state"] = _inv_state(r)
		r["by"] = frappe.get_cached_value("User", r.owner, "full_name") or r.owner
	return rows


def _fill_invoice(doc, data):
	"""Copy the form data onto a Purchase Invoice; used for new invoices and for edits."""
	company = _company()
	cost_center = frappe.get_cached_value("Company", company, "cost_center")
	try:
		import erpnext

		perpetual = erpnext.is_perpetual_inventory_enabled(company)
	except Exception:
		perpetual = False

	doc.company = company
	doc.supplier = data.get("supplier")
	doc.bill_no = data.get("bill_no") or None
	doc.bill_date = data.get("bill_date") or None
	doc.posting_date = today()
	doc.due_date = data.get("due_date") or today()
	doc.remarks = data.get("remarks") or ""
	doc.update_stock = 0
	doc.set("items", [])
	doc.set("taxes", [])
	owner_user = data.get("owner_user") or frappe.session.user
	if not frappe.db.exists("User", owner_user):
		frappe.throw("Choose the owner of the work or product")
	doc.praxis_owner = owner_user
	doc.praxis_pay_type = data.get("pay_type") or None

	for ln in data.get("lines") or []:
		qty = frappe.utils.flt(ln.get("qty")) or 1
		rate = frappe.utils.flt(ln.get("rate"))
		if ln.get("kind") == "stock":
			if not ln.get("item_code"):
				continue
			if not data.get("warehouse"):
				frappe.throw("Choose the warehouse for stock items")
			item = frappe.get_cached_doc("Item", ln["item_code"])
			if not item.is_stock_item:
				frappe.throw(f"{item.name} is not a stock item")
			doc.update_stock = 1
			doc.set_warehouse = data["warehouse"]
			row = {
				"item_code": item.name,
				"item_name": item.item_name,
				"description": item.description or item.item_name,
				"qty": qty,
				"rate": rate,
				"uom": item.stock_uom,
				"stock_uom": item.stock_uom,
				"conversion_factor": 1,
				"warehouse": data["warehouse"],
				"cost_center": cost_center,
			}
			if not perpetual:
				row["expense_account"] = data.get("expense_account")
			doc.append("items", row)
		else:
			desc = (ln.get("description") or "").strip()
			if not desc:
				continue
			doc.append(
				"items",
				{
					"item_name": desc[:140],
					"description": desc,
					"qty": qty,
					"rate": rate,
					"uom": "Nos",
					"stock_uom": "Nos",
					"conversion_factor": 1,
					"expense_account": data.get("expense_account"),
					"cost_center": cost_center,
					"praxis_log_service": 1 if frappe.utils.cint(ln.get("log")) else 0,
					"praxis_next_due": ln.get("due") or None,
				},
			)
	if not doc.items:
		frappe.throw("Add at least one invoice line")

	template = data.get("tax_template")
	if template:
		doc.taxes_and_charges = template
		from erpnext.controllers.accounts_controller import get_taxes_and_charges

		for t in get_taxes_and_charges("Purchase Taxes and Charges Template", template) or []:
			doc.append("taxes", t)
	return owner_user


@frappe.whitelist()
def create_invoice(data):
	data = frappe.parse_json(data)
	doc = frappe.new_doc(PI)
	owner_user = _fill_invoice(doc, data)
	doc.insert()
	if owner_user != frappe.session.user:
		# lets the owner open this invoice even though somebody else entered it
		frappe.share.add(PI, doc.name, owner_user, read=1, write=0, share=0, notify=0)
	return doc.name


@frappe.whitelist()
def update_invoice(name, data):
	"""Edit a draft or a rejected invoice (lines, rates, description). Submit again with invoice_action."""
	data = frappe.parse_json(data)
	doc = frappe.get_doc(PI, name)
	doc.check_permission("write")
	state = _inv_state(doc.as_dict())
	if doc.docstatus != 0 or state not in ("Draft", "Rejected"):
		frappe.throw("Only a draft or a rejected invoice can be edited.")
	if state == "Rejected":
		apply_workflow(doc, "Revise")
		doc = frappe.get_doc(PI, name)
	owner_user = _fill_invoice(doc, data)
	doc.save()
	if owner_user != doc.owner:
		frappe.share.add(PI, doc.name, owner_user, read=1, write=0, share=0, notify=0)
	return doc.name


@frappe.whitelist()
def get_invoice(name):
	doc = frappe.get_doc(PI, name)
	doc.check_permission("read")

	actions = []
	try:
		from frappe.model.workflow import get_transitions

		actions = list(dict.fromkeys(t.action for t in get_transitions(doc)))
	except Exception:
		actions = []

	activity = [
		{
			"what": "Invoice entered",
			"who": frappe.get_cached_value("User", doc.owner, "full_name") or doc.owner,
			"when": str(doc.creation)[:16],
		}
	]
	for c in frappe.get_all(
		"Comment",
		filters={"reference_doctype": PI, "reference_name": name, "comment_type": ["in", ["Comment", "Workflow"]]},
		fields=["content", "owner", "creation"],
		order_by="creation asc",
	):
		activity.append(
			{
				"what": frappe.utils.strip_html(c.content or ""),
				"who": frappe.get_cached_value("User", c.owner, "full_name") or c.owner,
				"when": str(c.creation)[:16],
			}
		)
	activity.reverse()

	payments = []
	for ref in frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_doctype": PI, "reference_name": name},
		fields=["parent", "allocated_amount"],
	):
		pe = frappe.db.get_value(
			"Payment Entry",
			ref.parent,
			["name", "posting_date", "mode_of_payment", "reference_no", "docstatus"],
			as_dict=True,
		)
		if pe and pe.docstatus == 1:
			payments.append(
				{
					"name": pe.name,
					"date": str(pe.posting_date),
					"mode": pe.mode_of_payment,
					"ref": pe.reference_no,
					"amount": ref.allocated_amount,
				}
			)

	state_now = _inv_state(doc.as_dict())
	owner_id = doc.get("praxis_owner") or doc.owner
	actions = [a for a in actions if a != "Confirm for Payment"]
	return {
		"can_edit": 1 if (doc.docstatus == 0 and state_now in ("Draft", "Rejected") and frappe.has_permission(PI, "write", doc)) else 0,
		"tax_template": doc.get("taxes_and_charges") or "",
		"warehouse": doc.get("set_warehouse") or "",
		"expense_account": next((i.expense_account for i in doc.items if i.expense_account), ""),
		"owner_id": owner_id,
		"owner": frappe.get_cached_value("User", owner_id, "full_name") or owner_id,
		"pay_type": doc.get("praxis_pay_type") or "",
		"can_ack": 1 if (state_now == "Pending Acknowledgement" and (frappe.session.user == owner_id or "System Manager" in frappe.get_roles())) else 0,
		"ack": {
			"work_done": doc.get("praxis_work_done") or "",
			"satisfaction": doc.get("praxis_satisfaction") or "",
			"note": doc.get("praxis_ack_note") or "",
			"by": frappe.get_cached_value("User", doc.get("praxis_ack_by"), "full_name") if doc.get("praxis_ack_by") else "",
			"on": str(doc.get("praxis_ack_on") or "")[:16],
		},
		"name": doc.name,
		"state": state_now,
		"docstatus": doc.docstatus,
		"supplier": doc.supplier_name or doc.supplier,
		"supplier_id": doc.supplier,
		"supplier_verified": 1 if (not _sup_ready() or frappe.db.get_value("Supplier", doc.supplier, "praxis_verified")) else 0,
		"bill_no": doc.bill_no or "",
		"bill_date": str(doc.bill_date or ""),
		"due_date": str(doc.due_date or ""),
		"remarks": doc.remarks or "",
		"by": frappe.get_cached_value("User", doc.owner, "full_name") or doc.owner,
		"net_total": doc.net_total,
		"tax_total": doc.total_taxes_and_charges,
		"grand_total": doc.grand_total,
		"outstanding": doc.outstanding_amount,
		"lines": [
			{
				"desc": i.description or i.item_name,
				"item": i.item_code if (i.item_code and i.warehouse and doc.update_stock) else "",
				"qty": i.qty,
				"rate": i.rate,
				"amount": i.amount,
				"account": i.expense_account,
				"stock": 1 if i.item_code and i.warehouse and doc.update_stock else 0,
				"warehouse": i.warehouse if doc.update_stock else "",
				"service": i.get("praxis_log_service") or 0,
				"due": str(i.get("praxis_next_due") or ""),
			}
			for i in doc.items
		],
		"taxes": [{"desc": t.description, "amount": t.tax_amount} for t in doc.taxes],
		"actions": actions,
		"activity": activity,
		"attachments": _attachments(name),
		"payments": payments,
		"modes": frappe.get_all("Mode of Payment", filters={"enabled": 1}, pluck="name"),
	}


@frappe.whitelist()
def acknowledge_invoice(name, data):
	"""The owner of the work or product confirms it before the invoice goes to the Director."""
	data = frappe.parse_json(data)
	doc = frappe.get_doc(PI, name)
	owner_user = doc.get("praxis_owner") or doc.owner
	if frappe.session.user != owner_user and "System Manager" not in frappe.get_roles():
		frappe.throw("Only the owner of this work or product can confirm it")
	if _inv_state(doc.as_dict()) != "Pending Acknowledgement":
		frappe.throw("This invoice is not waiting for acknowledgement")
	work = data.get("work_done")
	sat = data.get("satisfaction")
	note = (data.get("note") or "").strip()
	if work not in ("Complete", "Pending"):
		frappe.throw("Say whether the work is complete or still pending")
	if sat not in ("Bad", "Average", "Good", "Great"):
		frappe.throw("Choose how satisfied you are: Bad, Average, Good or Great")
	if work == "Pending" and doc.get("praxis_pay_type") != "Advance":
		frappe.throw(
			"The work is still pending, so payment cannot be confirmed. "
			"Only an invoice marked as an Advance payment can be confirmed before the work is done."
		)
	if sat == "Bad" and len(note) < 10:
		frappe.throw("Please describe what was wrong. A rating of Bad needs a written reason.")
	doc.flags.ignore_permissions = True
	doc.praxis_work_done = work
	doc.praxis_satisfaction = sat
	doc.praxis_ack_note = note
	doc.praxis_ack_by = frappe.session.user
	doc.praxis_ack_on = frappe.utils.now_datetime()
	doc.save()
	doc.add_comment(
		"Comment",
		"Acknowledged by %s: work %s, satisfaction %s%s"
		% (frappe.get_cached_value("User", frappe.session.user, "full_name"), work.lower(), sat.lower(), (". " + note) if note else ""),
	)
	apply_workflow(doc, "Confirm for Payment")
	return {"name": name, "state": doc.workflow_state}


@frappe.whitelist()
def invoice_action(name, action, reason=None):
	doc = frappe.get_doc(PI, name)
	doc.check_permission("read")
	if action == "Confirm for Payment":
		frappe.throw("The owner confirms with the acknowledgement form")
	if action == "Submit for Approval":
		if not _attachments(name):
			frappe.throw("Attach a copy of the invoice before submitting")
		if not doc.get("praxis_owner"):
			doc.db_set("praxis_owner", doc.owner)
			doc.praxis_owner = doc.owner
	if action == "Mark as Paid":
		frappe.throw("Use Record payment to mark an invoice as paid")
	if reason:
		doc.add_comment("Comment", reason)
	apply_workflow(doc, action)
	return {"name": name, "state": doc.workflow_state}


@frappe.whitelist()
def pay_invoice(name, mode_of_payment, reference_no=None, reference_date=None):
	frappe.only_for(("Accounts User", "Accounts Manager", "System Manager"))
	from erpnext.accounts.doctype.journal_entry.journal_entry import get_default_bank_cash_account
	from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

	doc = frappe.get_doc(PI, name)
	if _inv_state(doc.as_dict()) != "Awaiting Payment":
		frappe.throw("This invoice is not waiting for payment")
	if _sup_ready() and not frappe.db.get_value("Supplier", doc.supplier, "praxis_verified"):
		frappe.throw("Payment is blocked: supplier %s is not verified. Open Suppliers and verify the PAN and bank details first." % (doc.supplier_name or doc.supplier))

	pe = get_payment_entry(PI, name)
	pe.mode_of_payment = mode_of_payment
	acct = get_default_bank_cash_account(doc.company, "Bank", mode_of_payment=mode_of_payment)
	if acct:
		pe.paid_from = acct.get("account")
		pe.paid_from_account_currency = acct.get("account_currency")
		pe.paid_from_account_balance = acct.get("account_balance")
	pe.reference_no = reference_no or ""
	pe.reference_date = reference_date or today()
	pe.insert()
	pe.submit()

	doc.reload()
	apply_workflow(doc, "Mark as Paid")
	return {"payment_entry": pe.name, "state": doc.workflow_state}


def _tally_ready():
	return frappe.get_meta("Payment Entry").has_field("praxis_tally_status")


@frappe.whitelist()
def get_payments_data():
	frappe.only_for(ACCOUNTS)
	today_d = getdate(today())
	inv = frappe.get_all(
		PI,
		filters={"docstatus": 1, "outstanding_amount": [">", 0.01]},
		fields=["name", "supplier", "supplier_name", "bill_no", "bill_date", "due_date", "grand_total",
			"outstanding_amount", "workflow_state", "docstatus"],
		order_by="due_date asc",
		limit_page_length=500,
	)
	inv = [r for r in inv if _inv_state(r) == "Awaiting Payment"]
	sup_fields = ["name"]
	if _sup_ready():
		sup_fields += ["praxis_verified", "praxis_bank_holder", "praxis_bank_name", "praxis_account_no", "praxis_ifsc"]
	sups = {
		s.name: s
		for s in frappe.get_all("Supplier", filters={"name": ["in", list({r.supplier for r in inv}) or [""]]}, fields=sup_fields)
	}
	due_ok = due_blocked = amt_ok = amt_blocked = overdue = 0
	for r in inv:
		s = sups.get(r.supplier) or {}
		r["verified"] = 1 if (not _sup_ready() or s.get("praxis_verified")) else 0
		r["bank"] = (
			"%s, A/c %s, IFSC %s" % (s.get("praxis_bank_name") or "", s.get("praxis_account_no"), s.get("praxis_ifsc") or "")
			if s.get("praxis_account_no")
			else ""
		)
		r["holder"] = s.get("praxis_bank_holder") or ""
		r["overdue"] = 1 if r.due_date and getdate(r.due_date) < today_d else 0
		if r["verified"]:
			due_ok += 1
			amt_ok += flt(r.outstanding_amount)
		else:
			due_blocked += 1
			amt_blocked += flt(r.outstanding_amount)
		overdue += r["overdue"]
	pe_fields = ["name", "posting_date", "party", "party_name", "paid_amount", "mode_of_payment", "reference_no", "owner"]
	if _tally_ready():
		pe_fields.append("praxis_tally_status")
	paid = frappe.get_all(
		"Payment Entry",
		filters={"docstatus": 1, "payment_type": "Pay", "party_type": "Supplier"},
		fields=pe_fields,
		order_by="posting_date desc, creation desc",
		limit_page_length=200,
	)
	refs = {}
	if paid:
		for r in frappe.get_all(
			"Payment Entry Reference",
			filters={"parent": ["in", [p.name for p in paid]]},
			fields=["parent", "reference_name", "bill_no"],
		):
			refs.setdefault(r.parent, []).append(r.reference_name + (" (" + r.bill_no + ")" if r.bill_no else ""))
	month = str(today_d)[:7]
	month_total = 0
	for p in paid:
		p["invoices"] = ", ".join(refs.get(p.name, []))
		p["tally"] = p.get("praxis_tally_status") or "Not synced"
		p["by"] = frappe.utils.get_fullname(p.owner)
		if str(p.posting_date)[:7] == month:
			month_total += flt(p.paid_amount)
	return {
		"to_pay": inv,
		"paid": paid,
		"modes": frappe.get_all("Mode of Payment", filters={"enabled": 1}, pluck="name"),
		"kpis": {
			"due_count": due_ok, "due_amount": amt_ok, "blocked_count": due_blocked,
			"blocked_amount": amt_blocked, "overdue": overdue, "paid_month": month_total,
		},
	}


@frappe.whitelist()
def payment_pdf(name):
	from praxiserp.payment_print import render_pdf

	frappe.local.response.filename = "Receipt-%s.pdf" % name
	frappe.local.response.filecontent = render_pdf(name)
	frappe.local.response.type = "pdf"


def _services_due():
	if not frappe.db.exists("DocType", "Service Log"):
		return []
	try:
		rows = frappe.get_list(
			"Service Log",
			filters=[["next_due_date", "is", "set"], ["next_due_date", "<=", add_days(today(), 30)]],
			fields=["service_name", "next_due_date"],
			order_by="next_due_date asc",
			limit_page_length=5,
		)
	except Exception:
		return []
	out = []
	for r in rows:
		d = getdate(r.next_due_date)
		out.append({"name": r.service_name, "due": d.strftime("%d %b") + (" (overdue)" if d < getdate(today()) else "")})
	return out


@frappe.whitelist()
def get_service_logs():
	rows = frappe.get_list(
		"Service Log",
		fields=["name", "service_name", "supplier", "invoice", "service_date", "amount", "next_due_date"],
		order_by="next_due_date asc, service_date desc",
		limit_page_length=300,
	)
	t = getdate(today())
	for r in rows:
		r["supplier_name"] = (
			frappe.get_cached_value("Supplier", r.supplier, "supplier_name") if r.supplier else ""
		)
		if r.next_due_date:
			d = getdate(r.next_due_date)
			r["when"] = "overdue" if d < t else ("soon" if (d - t).days <= 30 else "later")
		else:
			r["when"] = "none"
	return rows


# ---------------------------------------------------------------- Tally (read-only)


def _tally_settings():
	return frappe.get_single("Tally Settings")


@frappe.whitelist()
def tally_get_settings():
	frappe.only_for(ACCOUNTS)
	s = _tally_settings()
	status = {}
	try:
		status = frappe.parse_json(s.import_status) if s.import_status else {}
	except Exception:
		pass
	return {
		"host": s.tally_host, "port": s.tally_port, "company": s.tally_company or "",
		"supplier_roots": s.supplier_roots, "expense_roots": s.expense_roots,
		"skip_groups": s.skip_groups or "", "status": status,
		"can_edit": 1 if set(frappe.get_roles()) & {"Accounts Manager", "System Manager"} else 0,
	}


@frappe.whitelist()
def tally_save_settings(data):
	frappe.only_for(("Accounts Manager", "System Manager"))
	d = frappe.parse_json(data)
	s = _tally_settings()
	for k, f in (
		("host", "tally_host"), ("port", "tally_port"), ("company", "tally_company"),
		("supplier_roots", "supplier_roots"), ("expense_roots", "expense_roots"), ("skip_groups", "skip_groups"),
	):
		if k in d:
			s.set(f, d.get(k))
	s.save(ignore_permissions=True)
	return "saved"


@frappe.whitelist()
def tally_test():
	"""Checks the connection and lists the companies Tally has open. Reads only."""
	frappe.only_for(ACCOUNTS)
	from praxiserp import tally

	s = _tally_settings()
	try:
		msg = tally.ping(s.tally_host, s.tally_port)
		cos = tally.companies(s.tally_host, s.tally_port)
	except tally.TallyError as e:
		return {"ok": 0, "message": str(e)}
	chosen = s.tally_company
	return {
		"ok": 1,
		"message": msg,
		"companies": cos,
		"company_ok": 1 if (chosen and chosen in cos) else 0,
		"company": chosen or "",
	}


@frappe.whitelist()
def tally_preview():
	frappe.only_for(ACCOUNTS)
	from praxiserp import tally

	s = _tally_settings()
	if not s.tally_company:
		frappe.throw("Choose the Tally company first, then save the settings")
	try:
		ledgers, groups = tally.fetch_all(s.tally_host, s.tally_port, s.tally_company)
	except tally.TallyError as e:
		frappe.throw(str(e))
	plan = tally.build_plan(
		ledgers, groups, tally.split(s.supplier_roots), tally.split(s.expense_roots), tally.split(s.skip_groups)
	)
	have = {(n or "").strip().lower() for n in frappe.get_all("Supplier", pluck="supplier_name")}
	new_by = {}
	for l in ledgers:
		if tally.clean_name(l["name"]).lower() not in have:
			new_by[l["parent"]] = new_by.get(l["parent"], 0) + 1
	for g in plan["supplier_groups"]:
		g["new"] = new_by.get(g["name"], 0)
	company = _company()
	existing = set(frappe.get_all("Account", filters={"company": company}, pluck="account_name"))
	exps = [
		{"name": e["name"], "label": tally.clean_name(e["name"]), "parent": e["parent"],
		 "exists": 1 if tally.clean_name(e["name"]) in existing else 0}
		for e in plan["expenses"]
	]
	return {"company": s.tally_company, "total_ledgers": len(ledgers), "supplier_groups": plan["supplier_groups"], "expenses": exps}


@frappe.whitelist()
def tally_import(data):
	frappe.only_for(("Accounts Manager", "System Manager"))
	d = frappe.parse_json(data)
	st = frappe.parse_json(_tally_settings().import_status or "{}")
	if st.get("state") == "running" and st.get("at") and frappe.utils.time_diff_in_seconds(frappe.utils.now(), st.get("at")) < 1800:
		frappe.throw("An import is already running")
	frappe.db.set_single_value(
		"Tally Settings", "import_status",
		frappe.as_json({"state": "running", "message": "Queued", "done": 0, "total": 0, "at": frappe.utils.now()}),
	)
	frappe.enqueue(
		"praxiserp.tally_import.run_import",
		queue="long",
		timeout=1800,
		groups=d.get("groups") or [],
		expenses=d.get("expenses") or [],
	)
	return "started"


@frappe.whitelist()
def tally_import_status():
	frappe.only_for(ACCOUNTS)
	try:
		return frappe.parse_json(_tally_settings().import_status or "{}")
	except Exception:
		return {}


def home_for(user=None):
	"""Where to send a person after login (used by the get_website_user_home_page hook).
	System Managers (admins, IT) land on the ERPNext desk; everyone else on /praxis."""
	user = user or frappe.session.user
	if not user or user == "Guest":
		return "praxis"
	try:
		roles = frappe.get_roles(user)
	except Exception:
		roles = []
	return "desk" if "System Manager" in roles else "praxis"


# ---------------------------------------------------------------- Documents (downloads)
DOC_ROLES = ("Purchase User", "Purchase Manager", "Accounts User", "Accounts Manager", "System Manager")


def _safe_name(s):
	import re

	return re.sub(r"[^A-Za-z0-9._ -]", "_", s or "file")


def _invoice_pdf_bytes(name):
	frappe.has_permission(PI, "read", name, throw=True)
	return frappe.get_print(PI, name, as_pdf=True)


@frappe.whitelist()
def get_documents():
	"""Purchase orders and invoices in one list, with their PDFs and uploaded bills."""
	frappe.only_for(DOC_ROLES)
	out = []
	pos = frappe.get_list(
		"Purchase Order",
		filters={"docstatus": 1},
		fields=["name", "supplier", "supplier_name", "transaction_date", "grand_total", "status", "owner"],
		order_by="transaction_date desc, creation desc",
		limit_page_length=1000,
	)
	for p in pos:
		out.append(
			{
				"kind": "po",
				"name": p.name,
				"supplier": p.supplier_name or p.supplier,
				"date": str(p.transaction_date or ""),
				"ref": "",
				"amount": p.grand_total or 0,
				"state": p.status,
				"by": frappe.get_cached_value("User", p.owner, "full_name") or p.owner,
				"files": [],
			}
		)
	pis = frappe.get_list(
		PI,
		filters={"docstatus": ["<", 2]},
		fields=[
			"name", "supplier", "supplier_name", "bill_no", "bill_date", "posting_date",
			"grand_total", "workflow_state", "docstatus", "owner", "outstanding_amount",
		],
		order_by="posting_date desc, creation desc",
		limit_page_length=1000,
	)
	files = {}
	if pis:
		for f in frappe.get_all(
			"File",
			filters={"attached_to_doctype": PI, "attached_to_name": ["in", [p.name for p in pis]]},
			fields=["file_name", "file_url", "attached_to_name"],
		):
			files.setdefault(f.attached_to_name, []).append({"name": f.file_name, "url": f.file_url})
	for p in pis:
		out.append(
			{
				"kind": "inv",
				"name": p.name,
				"supplier": p.supplier_name or p.supplier,
				"date": str(p.bill_date or p.posting_date or ""),
				"ref": p.bill_no or "",
				"amount": p.grand_total or 0,
				"state": _inv_state(p),
				"by": frappe.get_cached_value("User", p.owner, "full_name") or p.owner,
				"files": files.get(p.name, []),
			}
		)
	out.sort(key=lambda r: r["date"], reverse=True)
	return out


@frappe.whitelist()
def invoice_pdf(name):
	frappe.only_for(DOC_ROLES)
	frappe.local.response.filename = "%s.pdf" % _safe_name(name)
	frappe.local.response.filecontent = _invoice_pdf_bytes(name)
	frappe.local.response.type = "pdf"


@frappe.whitelist()
def download_documents(docs):
	"""ZIP of the selected purchase orders (PDF) and invoices (PDF plus uploaded bills). Up to 40 at a time."""
	import io
	import zipfile

	from praxiserp.po_print import render_pdf

	frappe.only_for(DOC_ROLES)
	names = [n.strip() for n in (docs or "").split(",") if n.strip()][:40]
	if not names:
		frappe.throw("Select at least one document")
	buf = io.BytesIO()
	skipped = []
	with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
		for n in names:
			try:
				if frappe.db.exists("Purchase Order", n):
					z.writestr("Purchase orders/%s.pdf" % _safe_name(n), render_pdf(n))
				elif frappe.db.exists(PI, n):
					z.writestr("Invoices/%s.pdf" % _safe_name(n), _invoice_pdf_bytes(n))
					for f in frappe.get_all(
						"File", filters={"attached_to_doctype": PI, "attached_to_name": n}, fields=["name", "file_name"]
					):
						try:
							content = frappe.get_doc("File", f.name).get_content()
							if isinstance(content, str):
								content = content.encode()
							z.writestr("Invoices/%s - bill - %s" % (_safe_name(n), _safe_name(f.file_name)), content)
						except Exception:
							skipped.append("%s: bill %s" % (n, f.file_name))
				else:
					skipped.append(n)
			except Exception:
				skipped.append(n)
		if skipped:
			z.writestr("NOT INCLUDED.txt", "These could not be added:\n" + "\n".join(skipped))
	frappe.local.response.filename = "praxis-documents-%s.zip" % today()
	frappe.local.response.filecontent = buf.getvalue()
	frappe.local.response.type = "download"
