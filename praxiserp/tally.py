"""Read-only client for the TallyPrime XML server.

SAFETY: this module can only send Export (read) requests. Every request passes
through _guard(), which refuses anything that could create, alter or delete
data in Tally. There is no code path in this file that writes to Tally.
"""
import html
import re
from urllib import request as urlrequest
from xml.sax.saxutils import escape


class TallyError(Exception):
	pass


_BAD = ("<TALLYMESSAGE", "ACTION=", "<IMPORTDATA", "<VOUCHER", "<TALLYREQUEST>IMPORT")


def _guard(xml):
	flat = re.sub(r"\s+", "", xml).upper()
	if "<TALLYREQUEST>EXPORT</TALLYREQUEST>" not in flat or any(b in flat for b in _BAD):
		raise TallyError("Blocked: only read (Export) requests are allowed. Nothing was sent to Tally.")


def _url(host, port):
	host = (host or "").strip()
	if not host or any(c in host for c in "/@ \\"):
		raise TallyError("The Tally server address is not valid")
	return "http://%s:%s" % (host, int(port or 9000))


def _post(host, port, xml, timeout=60):
	_guard(xml)
	req = urlrequest.Request(
		_url(host, port), data=xml.encode("utf-8"), headers={"Content-Type": "text/xml; charset=utf-8"}
	)
	try:
		with urlrequest.urlopen(req, timeout=timeout) as r:
			return r.read().decode("utf-8", errors="replace")
	except Exception as e:
		raise TallyError("Could not reach Tally at %s:%s (%s)" % (host, port, e))


def ping(host, port):
	"""Plain GET: asks the server whether it is up. Reads nothing from the books."""
	try:
		with urlrequest.urlopen(_url(host, port), timeout=8) as r:
			text = r.read().decode("utf-8", errors="replace")
	except Exception as e:
		raise TallyError("Could not reach Tally at %s:%s (%s)" % (host, port, e))
	if "tally" not in text.lower():
		raise TallyError("Something answered at %s:%s but it does not look like Tally" % (host, port))
	return re.sub(r"<[^>]+>", "", text).strip()


def companies(host, port):
	xml = (
		"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
		"<ID>List of Companies</ID></HEADER><BODY><DESC><STATICVARIABLES>"
		"<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES></DESC></BODY></ENVELOPE>"
	)
	out = _post(host, port, xml, 20)
	return [html.unescape(n).strip() for n in re.findall(r'<COMPANY NAME="([^"]*)"', out)]


def _collection(host, port, coll_id, tdl_type, methods, company):
	sv = "<SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>"
	if company:
		sv += "<SVCURRENTCOMPANY>%s</SVCURRENTCOMPANY>" % escape(company)
	nm = "".join("<NATIVEMETHOD>%s</NATIVEMETHOD>" % m for m in methods)
	xml = (
		"<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE>"
		"<ID>%s</ID></HEADER><BODY><DESC><STATICVARIABLES>%s</STATICVARIABLES><TDL><TDLMESSAGE>"
		'<COLLECTION NAME="%s" ISMODIFY="No"><TYPE>%s</TYPE>%s</COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>'
		% (coll_id, sv, coll_id, tdl_type, nm)
	)
	return _post(host, port, xml, 90)


def parse(xml, tag):
	out = []
	for m in re.finditer(r'<%s NAME="([^"]*)"[^>]*>(.*?)</%s>' % (tag, tag), xml, re.S):
		body = m.group(2)

		def f(t, body=body):
			x = re.search(r"<%s[^>]*>([^<]*)</%s>" % (t, t), body)
			return html.unescape(x.group(1)).strip() if x else ""

		out.append(
			{"name": html.unescape(m.group(1)), "parent": f("PARENT"), "pan": f("INCOMETAXNUMBER"), "gstin": f("PARTYGSTIN")}
		)
	return out


def fetch_all(host, port, company):
	"""Return (ledgers, groups). Reads only."""
	ledgers = parse(_collection(host, port, "PxLedgers", "Ledger", ["Name", "Parent"], company), "LEDGER")
	groups = parse(_collection(host, port, "PxGroups", "Group", ["Name", "Parent"], company), "GROUP")
	if not ledgers:
		raise TallyError("Tally returned no ledgers. Is the company open in Tally, and is the company name right?")
	try:  # best effort: PAN and GSTIN, if the ledger has them
		ids = parse(
			_collection(host, port, "PxLedgerIds", "Ledger", ["Name", "IncomeTaxNumber", "PartyGSTIN"], company), "LEDGER"
		)
		by = {i["name"]: i for i in ids}
		for l in ledgers:
			i = by.get(l["name"])
			if i:
				l["pan"], l["gstin"] = i["pan"], i["gstin"]
	except TallyError:
		pass
	return ledgers, groups


def descendants(groups, roots):
	kids = {}
	for g in groups:
		kids.setdefault(g["parent"], []).append(g["name"])
	out, stack = set(roots), list(roots)
	while stack:
		for c in kids.get(stack.pop(), []):
			if c not in out:
				out.add(c)
				stack.append(c)
	return out


def split(csv):
	return [x.strip() for x in re.split(r"[,\n]", csv or "") if x.strip()]


def build_plan(ledgers, groups, supplier_roots, expense_roots, skip_groups):
	skip = descendants(groups, skip_groups) if skip_groups else set()
	sup = descendants(groups, supplier_roots)
	exp = descendants(groups, expense_roots)
	counts = {}
	for l in ledgers:
		if l["parent"] in sup:
			counts[l["parent"]] = counts.get(l["parent"], 0) + 1
	return {
		"supplier_groups": [
			{"name": g, "count": n, "default_on": g not in skip} for g, n in sorted(counts.items(), key=lambda x: -x[1])
		],
		"expenses": [l for l in ledgers if l["parent"] in exp],
	}


def clean_name(name):
	return " ".join((name or "").split())
