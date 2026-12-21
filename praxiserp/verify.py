"""Format and checksum checks for Indian vendor identifiers.

These checks catch typos and invalid numbers. They do not prove that a number
belongs to the vendor: that needs documents (PAN card, cancelled cheque,
GST certificate) or a paid verification API.
"""
import re

PAN_RE = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")
PAN_TYPES = "PCHFATBLJG"
GSTIN_RE = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
IFSC_RE = re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$")
MOBILE_RE = re.compile(r"^[6-9][0-9]{9}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
CHARS = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"

_D = [
	[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5], [2, 3, 4, 0, 1, 7, 8, 9, 5, 6],
	[3, 4, 0, 1, 2, 8, 9, 5, 6, 7], [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
	[6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3], [8, 7, 6, 5, 9, 3, 2, 1, 0, 4],
	[9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_P = [
	[0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4], [5, 8, 0, 3, 7, 9, 6, 1, 4, 2],
	[8, 9, 1, 6, 0, 4, 3, 5, 2, 7], [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
	[2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def clean(v):
	return (v or "").strip().upper().replace(" ", "")


def check_pan(v):
	v = clean(v)
	if not PAN_RE.match(v):
		return "PAN must look like ABCDE1234F"
	if v[3] not in PAN_TYPES:
		return "The 4th letter of this PAN is not a valid holder type"
	return ""


def check_gstin(v):
	v = clean(v)
	if not GSTIN_RE.match(v):
		return "GSTIN must be 15 characters, for example 27ABCDE1234F1Z5"
	if not (1 <= int(v[:2]) <= 38 or v[:2] in ("97", "99")):
		return "GSTIN state code is not valid"
	total = 0
	for i, c in enumerate(v[:14]):
		prod = CHARS.index(c) * (1 if i % 2 == 0 else 2)
		total += prod // 36 + prod % 36
	if CHARS[(36 - total % 36) % 36] != v[14]:
		return "GSTIN check digit does not match: please re-check the number"
	return ""


def check_aadhaar(v):
	v = re.sub(r"\D", "", v or "")
	if len(v) != 12 or v[0] in "01":
		return "Aadhaar must be 12 digits and cannot start with 0 or 1"
	c = 0
	for i, ch in enumerate(reversed(v)):
		c = _D[c][_P[i % 8][int(ch)]]
	return "" if c == 0 else "Aadhaar number fails its checksum: please re-check"


def check_ifsc(v):
	return "" if IFSC_RE.match(clean(v)) else "IFSC must look like HDFC0001234"


def check_account(v):
	v = re.sub(r"\s", "", v or "")
	return "" if v.isdigit() and 9 <= len(v) <= 18 else "Account number must be 9 to 18 digits"


def check_mobile(v):
	v = re.sub(r"[\s+-]", "", v or "")
	if v.startswith("91") and len(v) == 12:
		v = v[2:]
	return "" if MOBILE_RE.match(v) else "Mobile must be a 10 digit Indian number"


def check_email(v):
	return "" if EMAIL_RE.match((v or "").strip()) else "Email address is not valid"


def check_pincode(v):
	return "" if re.fullmatch(r"[1-9][0-9]{5}", (v or "").strip()) else "PIN code must be 6 digits"


def check_all(d):
	"""Return {field: message} for every filled field that fails, plus
	cross-checks. Empty fields are not errors here; callers decide which
	fields are required."""
	e = {}
	rules = [
		("pan", check_pan), ("gstin", check_gstin), ("ifsc", check_ifsc),
		("account_no", check_account), ("mobile", check_mobile), ("email", check_email), ("pincode", check_pincode),
	]
	for key, fn in rules:
		if (d.get(key) or "").strip():
			m = fn(d.get(key))
			if m:
				e[key] = m
	if (d.get("msme") or "") == "Yes":
		if not (d.get("msme_no") or "").strip():
			e["msme_no"] = "Enter the Udyam registration number"
		else:
			m = check_udyam(d.get("msme_no"))
			if m:
				e["msme_no"] = m
	pan, gst = clean(d.get("pan")), clean(d.get("gstin"))
	if pan and gst and "pan" not in e and "gstin" not in e and gst[2:12] != pan:
		e["gstin"] = "The PAN inside this GSTIN (%s) does not match the PAN entered" % gst[2:12]
	return e


UDYAM_RE = re.compile(r"^UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}$")


def format_udyam(v):
	"""UDYAM-WB-00-0000000, accepting lower case and missing hyphens."""
	s = re.sub(r"[^A-Z0-9]", "", (v or "").upper())
	m = re.fullmatch(r"UDYAM([A-Z]{2})([0-9]{2})([0-9]{7})", s)
	return "UDYAM-%s-%s-%s" % m.groups() if m else (v or "").strip().upper()


def check_udyam(v):
	return "" if UDYAM_RE.match(format_udyam(v)) else "Udyam number looks like UDYAM-WB-00-0000000"


def mask_aadhaar(v):
	v = re.sub(r"\D", "", v or "")
	return "XXXX XXXX " + v[-4:] if len(v) == 12 else ""
