"""Purchase order PDF, rendered from our own layout (not the ERPNext print format)."""
import frappe
from frappe.utils import flt, fmt_money, formatdate

HTML = """
<style>
body{font-family:Arial,Helvetica,sans-serif;font-size:11px;color:#111}
h1{font-size:20px;margin:0}
.muted{color:#555}
table{width:100%;border-collapse:collapse}
.hd td{vertical-align:top}
.box{border:1px solid #bbb;padding:8px;vertical-align:top}
.items th{background:#eee;border:1px solid #bbb;padding:6px;text-align:left}
.items td{border:1px solid #bbb;padding:6px;vertical-align:top}
.r{text-align:right}
.tot td{padding:3px 6px}
.small{font-size:10px}
</style>
<table class="hd"><tr>
<td style="width:60%"><h1>{{ company }}</h1><div class="muted">{{ company_address }}</div>{% if company_gstin %}<div>GSTIN: {{ company_gstin }}</div>{% endif %}</td>
<td class="r"><h1>PURCHASE ORDER</h1><div><b>{{ po.name }}</b></div><div>Date: {{ date }}</div>{% if required_by %}<div>Required by: {{ required_by }}</div>{% endif %}</td>
</tr></table>
<br>
<table><tr>
<td class="box" style="width:50%"><b>Supplier</b><br>{{ s.supplier_name }}<br>{{ s.address }}{% if s.city %}, {{ s.city }}{% endif %}{% if s.state %}, {{ s.state }}{% endif %} {{ s.pincode }}
<br>{% if s.contact_person %}Contact: {{ s.contact_person }}<br>{% endif %}{% if s.mobile %}Mobile: {{ s.mobile }}<br>{% endif %}{% if s.email %}Email: {{ s.email }}<br>{% endif %}
{% if s.gstin %}GSTIN: {{ s.gstin }}<br>{% endif %}{% if s.pan %}PAN: {{ s.pan }}{% endif %}</td>
<td class="box"><b>Deliver to</b><br>{{ deliver_to }}<br><br><b>Prepared by</b><br>{{ prepared_by }}</td>
</tr></table>
<br>
<table class="items"><tr><th style="width:4%">#</th><th>Item and description</th><th style="width:8%" class="r">Qty</th><th style="width:7%">Unit</th><th style="width:13%" class="r">Rate</th><th style="width:8%" class="r">Disc %</th><th style="width:14%" class="r">Amount</th></tr>
{% for i in lines %}<tr><td>{{ loop.index }}</td><td><b>{{ i.item_name }}</b>{% if i.description and i.description != i.item_name %}<br><span class="muted">{{ i.description }}</span>{% endif %}</td>
<td class="r">{{ i.qty }}</td><td>{{ i.uom }}</td><td class="r">{{ i.price }}</td><td class="r">{{ i.disc }}</td><td class="r">{{ i.amount }}</td></tr>{% endfor %}</table>
<br>
<table><tr><td style="width:55%;vertical-align:top"><b>Amount in words</b><br>{{ words }}</td><td>
<table class="tot"><tr><td>Sub total</td><td class="r">{{ net }}</td></tr>
{% for t in taxes %}<tr><td>{{ t.desc }}</td><td class="r">{{ t.amount }}</td></tr>{% endfor %}
<tr><td><b>Grand total</b></td><td class="r"><b>{{ grand }}</b></td></tr></table></td></tr></table>
{% if terms %}<br><b>Terms and conditions</b><div class="small">{{ terms }}</div>{% endif %}
<br><br><br><table><tr><td class="small muted">This is a system generated purchase order.</td><td class="r">Authorised signatory</td></tr></table>
"""


def _supplier(po):
	d = frappe._dict(supplier_name=po.supplier_name or po.supplier)
	try:
		s = frappe.get_doc("Supplier", po.supplier)
		for k in ("contact_person", "mobile", "email", "address", "city", "state", "pincode", "pan", "gstin"):
			d[k] = s.get("praxis_" + k) or ""
	except Exception:
		pass
	return d


def _company_info(company):
	addr, gstin = "", ""
	try:
		from frappe.contacts.doctype.address.address import get_address_display, get_default_address

		a = get_default_address("Company", company)
		if a:
			addr = get_address_display(a).replace("<br>", ", ").replace("\n", ", ")
		gstin = frappe.db.get_value("Company", company, "tax_id") or ""
	except Exception:
		pass
	return addr, gstin


def render_pdf(name):
	po = frappe.get_doc("Purchase Order", name)
	po.check_permission("read")
	if po.docstatus != 1:
		frappe.throw("Submit the order first: the PDF is available only for submitted orders")
	cur = po.currency
	money = lambda v: fmt_money(flt(v), currency=cur)
	addr, gstin = _company_info(po.company)
	ctx = {
		"po": po,
		"company": po.company,
		"company_address": addr,
		"company_gstin": gstin,
		"date": formatdate(po.transaction_date),
		"required_by": formatdate(po.schedule_date) if po.schedule_date else "",
		"s": _supplier(po),
		"deliver_to": (po.get("set_warehouse") or po.company),
		"prepared_by": frappe.utils.get_fullname(po.owner),
		"lines": [
			{
				"item_name": i.item_name,
				"description": frappe.utils.strip_html(i.description or "").strip(),
				"qty": i.qty,
				"uom": i.uom,
				"price": money(i.price_list_rate or i.rate),
				"disc": flt(i.discount_percentage),
				"amount": money(i.amount),
			}
			for i in po.items
		],
		"net": money(po.net_total),
		"taxes": [{"desc": t.description, "amount": money(t.tax_amount)} for t in po.taxes],
		"grand": money(po.grand_total),
		"words": po.in_words or frappe.utils.money_in_words(po.grand_total, cur),
		"terms": frappe.utils.strip_html(po.terms or "").strip(),
	}
	html = frappe.render_template(HTML, ctx)
	from frappe.utils.pdf import get_pdf

	return get_pdf(html)
