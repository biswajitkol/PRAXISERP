"""Payment receipt (payment voucher) PDF."""
import frappe
from frappe.utils import flt, fmt_money, formatdate

HTML = """
<style>
body{font-family:Arial,Helvetica,sans-serif;font-size:11px;color:#111}
h1{font-size:20px;margin:0}
.muted{color:#555}
table{width:100%;border-collapse:collapse}
.box{border:1px solid #bbb;padding:8px;vertical-align:top}
.items th{background:#eee;border:1px solid #bbb;padding:6px;text-align:left}
.items td{border:1px solid #bbb;padding:6px}
.r{text-align:right}
.big{font-size:16px;font-weight:bold}
</style>
<table><tr>
<td style="width:60%"><h1>{{ company }}</h1><div class="muted">{{ company_address }}</div></td>
<td class="r"><h1>PAYMENT RECEIPT</h1><div><b>{{ pe.name }}</b></div><div>Date: {{ date }}</div></td>
</tr></table>
<br>
<table><tr>
<td class="box" style="width:50%"><b>Paid to</b><br>{{ s.supplier_name }}<br>{% if s.address %}{{ s.address }}<br>{% endif %}{% if s.gstin %}GSTIN: {{ s.gstin }}<br>{% endif %}{% if s.pan %}PAN: {{ s.pan }}<br>{% endif %}
{% if s.account_no %}Bank: {{ s.bank_name }}, A/c {{ s.account_no }}, IFSC {{ s.ifsc }}{% endif %}</td>
<td class="box"><b>Payment details</b><br>Mode: {{ pe.mode_of_payment or "-" }}<br>Reference / UTR: {{ pe.reference_no or "-" }}<br>Reference date: {{ ref_date }}<br>Paid from: {{ pe.paid_from }}</td>
</tr></table>
<br>
<table class="items"><tr><th>Against invoice</th><th>Supplier bill no</th><th class="r" style="width:18%">Amount paid</th></tr>
{% for r in refs %}<tr><td>{{ r.name }}</td><td>{{ r.bill_no or "-" }}</td><td class="r">{{ r.amount }}</td></tr>{% endfor %}
<tr><td colspan="2" class="r"><b>Total paid</b></td><td class="r big">{{ total }}</td></tr></table>
<br><b>Amount in words:</b> {{ words }}
<br><br><br><br>
<table><tr><td class="muted">Prepared by: {{ prepared_by }}<br>This is a system generated receipt.</td><td class="r">Authorised signatory</td></tr></table>
"""


def render_pdf(name):
	from praxiserp.po_print import _company_info

	pe = frappe.get_doc("Payment Entry", name)
	pe.check_permission("read")
	if pe.docstatus != 1:
		frappe.throw("This payment is not submitted")
	cur = pe.paid_from_account_currency or "INR"
	money = lambda v: fmt_money(flt(v), currency=cur)
	s = frappe._dict(supplier_name=pe.party_name or pe.party)
	try:
		sd = frappe.get_doc("Supplier", pe.party)
		for k in ("address", "gstin", "pan", "bank_name", "account_no", "ifsc"):
			s[k] = sd.get("praxis_" + k) or ""
	except Exception:
		pass
	addr, _g = _company_info(pe.company)
	refs = [
		{
			"name": r.reference_name,
			"bill_no": r.get("bill_no") or "",
			"amount": money(r.allocated_amount),
		}
		for r in pe.references
	]
	ctx = {
		"pe": pe,
		"company": pe.company,
		"company_address": addr,
		"date": formatdate(pe.posting_date),
		"ref_date": formatdate(pe.reference_date) if pe.reference_date else "-",
		"s": s,
		"refs": refs,
		"total": money(pe.paid_amount),
		"words": frappe.utils.money_in_words(pe.paid_amount, cur),
		"prepared_by": frappe.utils.get_fullname(pe.owner),
	}
	from frappe.utils.pdf import get_pdf

	return get_pdf(frappe.render_template(HTML, ctx))
