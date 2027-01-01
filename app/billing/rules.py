"""The billing rules: country -> company, KYC, amounts, and what a ticket still needs. Plain code: billing the wrong
company is a costly mistake, so nothing here is decided by AI and nothing unknown falls through to a default."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Optional
from urllib.parse import urlparse

ENTITIES = ("IN", "UK", "UAE", "INTL")
GATEWAYS = ("Stripe", "Razorpay", "PayPal", "Bank transfer", "Other")
CURRENCIES = ("INR", "USD", "GBP", "AED", "EUR")
# The company's name and the currency it must bill in ("" = any: not confirmed by accounts yet). Editable in settings.
DEFAULT_ENTITIES = {
    "IN": {"name": "Technology (India)", "currency": "INR"},
    "UK": {"name": "UK company", "currency": ""},
    "UAE": {"name": "Dubai company", "currency": ""},
    "INTL": {"name": "Superhero", "currency": "USD"},
}

IN, UK, UAE = "India", "United Kingdom", "United Arab Emirates"
_ALIASES = {
    IN: ["in", "ind", "bharat", "republic of india"],
    UK: ["uk", "u.k.", "gb", "gbr", "great britain", "britain", "england", "scotland", "wales", "northern ireland"],
    UAE: ["uae", "u.a.e.", "are", "emirates", "dubai", "abu dhabi", "sharjah"],
    "United States": ["us", "u.s.", "usa", "u.s.a.", "united states of america", "america"],
    "South Korea": ["korea", "republic of korea"], "Russia": ["russian federation"], "Vietnam": ["viet nam"],
    "Czechia": ["czech republic"], "Turkey": ["turkiye", "türkiye"], "Netherlands": ["holland", "the netherlands"],
    "Ivory Coast": ["cote d'ivoire", "côte d'ivoire"], "Myanmar": ["burma"], "Macau": ["macao"],
}
_NAMES = """Afghanistan|Albania|Algeria|Andorra|Angola|Antigua and Barbuda|Argentina|Armenia|Aruba|Australia|Austria|Azerbaijan|Bahamas|Bahrain|
Bangladesh|Barbados|Belarus|Belgium|Belize|Benin|Bermuda|Bhutan|Bolivia|Bosnia and Herzegovina|Botswana|Brazil|British Virgin Islands|Brunei|
Bulgaria|Burkina Faso|Burundi|Cambodia|Cameroon|Canada|Cape Verde|Cayman Islands|Central African Republic|Chad|Chile|China|Colombia|Comoros|
Congo|Costa Rica|Croatia|Cuba|Curacao|Cyprus|Czechia|Democratic Republic of the Congo|Denmark|Djibouti|Dominica|Dominican Republic|Ecuador|
Egypt|El Salvador|Equatorial Guinea|Eritrea|Estonia|Eswatini|Ethiopia|Fiji|Finland|France|Gabon|Gambia|Georgia|Germany|Ghana|Gibraltar|Greece|
Grenada|Guatemala|Guernsey|Guinea|Guinea-Bissau|Guyana|Haiti|Honduras|Hong Kong|Hungary|Iceland|India|Indonesia|Iran|Iraq|Ireland|Isle of Man|
Israel|Italy|Ivory Coast|Jamaica|Japan|Jersey|Jordan|Kazakhstan|Kenya|Kiribati|Kosovo|Kuwait|Kyrgyzstan|Laos|Latvia|Lebanon|Lesotho|Liberia|
Libya|Liechtenstein|Lithuania|Luxembourg|Macau|Madagascar|Malawi|Malaysia|Maldives|Mali|Malta|Marshall Islands|Mauritania|Mauritius|Mexico|
Micronesia|Moldova|Monaco|Mongolia|Montenegro|Morocco|Mozambique|Myanmar|Namibia|Nauru|Nepal|Netherlands|New Zealand|Nicaragua|Niger|Nigeria|
North Korea|North Macedonia|Norway|Oman|Pakistan|Palau|Palestine|Panama|Papua New Guinea|Paraguay|Peru|Philippines|Poland|Portugal|Puerto Rico|
Qatar|Romania|Russia|Rwanda|Saint Kitts and Nevis|Saint Lucia|Saint Vincent and the Grenadines|Samoa|San Marino|Sao Tome and Principe|
Saudi Arabia|Senegal|Serbia|Seychelles|Sierra Leone|Singapore|Slovakia|Slovenia|Solomon Islands|Somalia|South Africa|South Korea|South Sudan|
Spain|Sri Lanka|Sudan|Suriname|Sweden|Switzerland|Syria|Taiwan|Tajikistan|Tanzania|Thailand|Timor-Leste|Togo|Tonga|Trinidad and Tobago|Tunisia|
Turkey|Turkmenistan|Tuvalu|Uganda|Ukraine|United Arab Emirates|United Kingdom|United States|Uruguay|Uzbekistan|Vanuatu|Vatican City|Venezuela|
Vietnam|Yemen|Zambia|Zimbabwe"""
COUNTRIES = tuple(n.strip() for n in _NAMES.replace("\n", "").split("|"))
# ISO codes, in the order of the names above (Giddh asks for them)
_CODES = """AF AL DZ AD AO AG AR AM AW AU AT AZ BS BH BD BB BY BE BZ BJ BM BT BO BA BW BR VG BN BG BF BI KH CM CA CV KY CF TD CL CN CO KM CG CR HR CU CW
CY CZ CD DK DJ DM DO EC EG SV GQ ER EE SZ ET FJ FI FR GA GM GE DE GH GI GR GD GT GG GN GW GY HT HN HK HU IS IN ID IR IQ IE IM IL IT CI JM JP
JE JO KZ KE KI XK KW KG LA LV LB LS LR LY LI LT LU MO MG MW MY MV ML MT MH MR MU MX FM MD MC MN ME MA MZ MM NA NR NP NL NZ NI NE NG KP MK NO
OM PK PW PS PA PG PY PE PH PL PT PR QA RO RU RW KN LC VC WS SM ST SA SN RS SC SL SG SK SI SB SO ZA KR SS ES LK SD SR SE CH SY TW TJ TZ TH TL
TG TO TT TN TR TM TV UG UA AE GB US UY UZ VU VA VE VN YE ZM ZW"""
CODES = dict(zip(COUNTRIES, _CODES.split()))
# Indian states: the first two digits of a GSTIN -> (code, name). The state decides between CGST + SGST and IGST.
STATES = {"01": ("JK", "Jammu and Kashmir"), "02": ("HP", "Himachal Pradesh"), "03": ("PB", "Punjab"), "04": ("CH", "Chandigarh"), "05": ("UK", "Uttarakhand"),
          "06": ("HR", "Haryana"), "07": ("DL", "Delhi"), "08": ("RJ", "Rajasthan"), "09": ("UP", "Uttar Pradesh"), "10": ("BR", "Bihar"), "11": ("SK", "Sikkim"),
          "12": ("AR", "Arunachal Pradesh"), "13": ("NL", "Nagaland"), "14": ("MN", "Manipur"), "15": ("MZ", "Mizoram"), "16": ("TR", "Tripura"),
          "17": ("ML", "Meghalaya"), "18": ("AS", "Assam"), "19": ("WB", "West Bengal"), "20": ("JH", "Jharkhand"), "21": ("OR", "Odisha"), "22": ("CG", "Chhattisgarh"),
          "23": ("MP", "Madhya Pradesh"), "24": ("GJ", "Gujarat"), "26": ("DN", "Dadra and Nagar Haveli and Daman and Diu"), "27": ("MH", "Maharashtra"),
          "29": ("KA", "Karnataka"), "30": ("GA", "Goa"), "31": ("LD", "Lakshadweep"), "32": ("KL", "Kerala"), "33": ("TN", "Tamil Nadu"), "34": ("PY", "Puducherry"),
          "35": ("AN", "Andaman and Nicobar Islands"), "36": ("TS", "Telangana"), "37": ("AP", "Andhra Pradesh"), "38": ("LA", "Ladakh")}
STATE_NAMES = tuple(sorted(name for _, name in STATES.values()))


def _key(s: str) -> str:
    return re.sub(r"[\s.]+", " ", (s or "").strip().lower()).strip(" ,;")


_LOOKUP = {_key(n): n for n in COUNTRIES} | {_key(a): n for n, names in _ALIASES.items() for a in names}


def country(value: str) -> Optional[str]:
    """The country's standard name, or None when it is not one we know (a person then chooses)."""
    return _LOOKUP.get(_key(value))


def country_in_text(name: str, text: str) -> bool:
    """Is this country itself named in the email? (Short codes only count in capitals: 'us' and 'in' are words.)"""
    for n in [name, *_ALIASES.get(name, [])]:
        short = len(n.replace(".", "")) <= 3
        pat = r"(?<![A-Za-z])" + re.escape(n.upper() if short else n) + r"(?![A-Za-z])"
        if re.search(pat, text, 0 if short else re.I):
            return True
    return False


def entity_for(country_name: Optional[str]) -> Optional[str]:
    """India, the UK and the UAE have their own company; every other known country is billed in USD."""
    if not country_name or country_name not in COUNTRIES:
        return None
    return {IN: "IN", UK: "UK", UAE: "UAE"}.get(country_name, "INTL")


def entity_of(t: dict) -> Optional[str]:
    """The company that bills this request: by country, unless a person decided that a UK or UAE client who pays in US
    dollars is billed by the USD company."""
    ent = entity_for(t.get("country"))
    return "INTL" if ent in ("UK", "UAE") and t.get("billed_as") == "INTL" else ent


def books_in(e: dict) -> str:
    """The currency a company bills in: what Giddh says once it is linked, else the setting."""
    return (e.get("giddh") or {}).get("currency") or e.get("currency") or ""


def to_minor(value) -> Optional[int]:
    """'1,18,000.50' -> 11800050 (paise / cents). None when it is not a positive amount with at most two decimals."""
    s = re.sub(r"[,\s]", "", str(value if value is not None else ""))
    if not re.fullmatch(r"\d{1,12}(\.\d{1,2})?", s):
        return None
    try:
        n = int(Decimal(s) * 100)
    except InvalidOperation:
        return None
    return n if n > 0 else None


def show(minor: Optional[int], currency: str = "") -> str:
    """11800050, 'INR' -> 'INR 1,18,000.50' (Indian grouping for rupees)."""
    if minor is None:
        return ""
    whole, frac = divmod(minor, 100)
    s = f"{whole:,}"
    if currency == "INR" and whole > 999:
        head, tail = str(whole)[:-3], str(whole)[-3:]
        s = re.sub(r"(?<=\d)(?=(\d\d)+$)", ",", head) + "," + tail
    return f"{currency} {s}.{frac:02d}".strip()


GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]\b")


def state_for(country_name: Optional[str], gstin: str, text: str = "") -> str:
    """The Indian state: from the GSTIN, or the one state the text names. "" when it is not clear."""
    if country_name != IN:
        return ""
    if gstin and gstin[:2] in STATES:
        return STATES[gstin[:2]][1]
    found = [n for n in STATE_NAMES if re.search(rf"\b{re.escape(n)}\b", text, re.I)]
    return found[0] if len(found) == 1 else ""


def tax_number(value: str, country_name: Optional[str] = None) -> str:
    """The client's tax number (GSTIN, VAT number, TRN) without spaces and dashes; "" when it cannot be one of that country."""
    s = re.sub(r"[\s.\-/]", "", value or "").upper()
    if country_name == IN:
        return s if GSTIN.fullmatch(s) else ""
    if country_name == UK:
        s = s if s[:2] in ("GB", "XI") else "GB" + s
        return s if re.fullmatch(r"(?:GB|XI)\d{9}(?:\d{3})?", s) else ""
    if country_name == UAE:
        s = s.removeprefix("TRN")
        return s if re.fullmatch(r"\d{15}", s) else ""
    return s if re.fullmatch(r"[A-Z\d]{5,20}", s) and len(re.sub(r"\D", "", s)) >= 5 else ""


EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def is_link(url: str) -> bool:
    u = urlparse((url or "").strip())
    return u.scheme == "https" and "." in (u.hostname or "") and not re.search(r"\s", url.strip())


def opens(url: str) -> bool:
    """A link that can go into an email: https, or this app itself while it runs on someone's own computer."""
    return is_link(url) or (url or "").startswith("http://localhost")


# ------------------------------------------------------------------------ what a ticket still needs
OPEN = ("new", "link_sent", "invoice_sent")
STATUSES = (*OPEN, "paid", "recorded", "closed")
REMIND_FIRST, REMIND_EVERY, REMIND_MAX = 5, 3, 5  # days, days, automatic reminders for one invoice


def kyc_ok(t: dict) -> bool:
    """Every client needs KYC, in every country: received once for the client, or a person's decision for this request."""
    return (t.get("kyc") or {}).get("status") in ("received", "waived")


def problems(t: dict, entities: dict) -> list[dict]:
    """What stops a payment link or an invoice from going out, in the order a person would fix it."""
    out = []

    def add(code, text):
        out.append({"code": code, "text": text})

    ent = entity_of(t)
    if t.get("old"):
        add("old", "This is an old email. Say whether it was already billed, or still has to be.")
    if t.get("maybe_same") and not t.get("separate"):
        add("duplicate", "The same client already has a request for the same amount. Open it and compare, so that nobody is billed twice.")
    if not ent:
        add("country", "Choose the customer's country. It decides which company bills.")
    if not (t.get("customer") or t.get("company")):
        add("customer", "Add the customer's name or company.")
    if not t.get("amount"):
        add("amount", "Add the amount to be paid.")
    if not t.get("currency"):
        add("currency", "Choose the currency.")
    s, cur = t.get("sum_check"), t.get("currency") or ""
    if s and t.get("amount"):
        add("sum", f"The amounts in the email do not add up: {show(s['base'], cur)} plus {s['tax']} tax is {show(s['expected'], cur)}, but it asks for {show(t['amount'], cur)}.")
    unsure = [f for f in t.get("unverified") or [] if t.get(f)]
    if unsure:
        add("unverified", "Check these, they could not be confirmed from the email's own text: " + ", ".join(unsure) + ". Save the details to confirm.")
    want = books_in(entities.get(ent) or {}) if ent else ""
    if want and t.get("currency") and t["currency"] != want and not (ent in ("UK", "UAE") and t.get("billed_as") == "own"):
        if ent in ("UK", "UAE"):
            add("who_bills", f"{entities[ent]['name']} keeps its books in {want}, but this request is in {t['currency']}. Choose who bills it.")
        else:
            add("currency_mismatch", f"{entities[ent]['name']} bills in {want}, but this request is in {t['currency']}.")
    if not kyc_ok(t):
        add("kyc", "Documents have arrived. Check them, then mark KYC as received." if t.get("kyc_docs") else "KYC has not been received. Ask for it, or continue without it.")
    if t.get("new_reply"):
        add("reply", "A new email has arrived. Read it first: it may change something." + (f" It mentions {', '.join(show(a) for a in t['reply_amounts'][:4])}." if t.get("reply_amounts") else ""))
    return out


def reminder_due(t: dict, now) -> bool:
    """An invoice or a payment link went out and no money came: remind after 5 days, then every 3."""
    import datetime as dt
    if t.get("status") not in ("invoice_sent", "link_sent") or t.get("no_reminders") or (t.get("giddh") or {}).get("paid"):
        return False
    sent = [d for d in t.get("drafts") or [] if d["state"] == "sent" and d.get("sent_at")]
    last = max((d["sent_at"] for d in sent if d["kind"] == "reminder"), default=None)
    first = min((d["sent_at"] for d in sent if d["kind"] == "invoice"), default=None) if t["status"] == "invoice_sent" else max((d["sent_at"] for d in sent if d["kind"] == "payment_link"), default=None)
    since, days = (last, REMIND_EVERY) if last else (first, REMIND_FIRST)
    return bool(since) and now - dt.datetime.fromisoformat(since) >= dt.timedelta(days=days)
