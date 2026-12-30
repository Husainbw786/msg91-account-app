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
EMAIL = re.compile(r"[A-Za-z0-9._%+'-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")


def is_link(url: str) -> bool:
    u = urlparse((url or "").strip())
    return u.scheme == "https" and "." in (u.hostname or "") and not re.search(r"\s", url.strip())


# ------------------------------------------------------------------------ what a ticket still needs
OPEN = ("new", "link_sent", "invoice_sent")
STATUSES = (*OPEN, "paid", "recorded", "closed")
REMIND_FIRST, REMIND_EVERY = 5, 3                 # days


def kyc_ok(t: dict) -> bool:
    return entity_for(t.get("country")) != "IN" or (t.get("kyc") or {}).get("status") in ("received", "waived")


def problems(t: dict, entities: dict) -> list[dict]:
    """What stops a payment link or an invoice from going out, in the order a person would fix it."""
    out = []

    def add(code, text):
        out.append({"code": code, "text": text})

    ent = entity_for(t.get("country"))
    if not ent:
        add("country", "Choose the customer's country. It decides which company bills.")
    if not (t.get("customer") or t.get("company")):
        add("customer", "Add the customer's name or company.")
    if not t.get("amount"):
        add("amount", "Add the amount to be paid.")
    if not t.get("currency"):
        add("currency", "Choose the currency.")
    unsure = [f for f in t.get("unverified") or [] if t.get(f)]
    if unsure:
        add("unverified", "Check these, they could not be confirmed from the email's own text: " + ", ".join(unsure) + ". Save the details to confirm.")
    want = (entities.get(ent) or {}).get("currency") if ent else ""
    if want and t.get("currency") and t["currency"] != want:
        add("currency_mismatch", f"{entities[ent]['name']} bills in {want}, but this request is in {t['currency']}.")
    if ent and not kyc_ok(t):
        add("kyc", "KYC has not been received. Ask for it, or continue without it.")
    return out


def reminder_due(t: dict, now) -> bool:
    """An invoice went out before the money came: remind after 5 days, then every 3."""
    import datetime as dt
    if t.get("status") != "invoice_sent":
        return False
    sent = [d for d in t.get("drafts") or [] if d["state"] == "sent" and d.get("sent_at")]
    last = max((d["sent_at"] for d in sent if d["kind"] == "reminder"), default=None)
    first = min((d["sent_at"] for d in sent if d["kind"] == "invoice"), default=None)
    since, days = (last, REMIND_EVERY) if last else (first, REMIND_FIRST)
    return bool(since) and now - dt.datetime.fromisoformat(since) >= dt.timedelta(days=days)
