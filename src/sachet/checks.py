"""Search-backed checks for an offer investigation."""

from __future__ import annotations

import re
from itertools import chain
from urllib.parse import urlsplit

from . import domains
from .models import Finding, Money, Severity, Source

# "Fraudulent transactions" is what a payments company says about its product, and "cheating in exams" is
# what a testing company says about its own. Neither is a report about the company.
_EXAM = r"(?:(?:an?|the|their|your|online|written|remote|entrance|hiring)\s+){0,3}(?:exam|test|assessment)"
_SCAM = re.compile(
    r"\b(?:scam(?:s|mers?|med|ming)?|"
    r"fraud(?:s|sters?|ulent(?!\s+(?:transaction|payment|charge|claim)s?\b)|"
    r"ulently(?!\s+(?:obtained|used|issued)\s+(?:\w+\s+)?(?:card|payment|transaction)s?\b))?|"
    rf"fakes?|beware|cheats?|complaints?|cheated(?!\s+(?:in|on|during)\s+{_EXAM})|"
    r"(?<!anti[ -])(?<!\bexam )(?<!\bdetect )(?<!\bdetects )(?<!\bprevent )(?<!\bprevents )"
    rf"cheating(?![ -](?:detection|prevention|free)|\s+(?:in|on|during)\s+{_EXAM}))\b", re.IGNORECASE)

# A company's fraud page names the scammers' mail domains as well as its own. Another domain on it is
# only trusted when a complete sentence has one of the three forms in _own_mail_domains and no other
# word. "Not", "fraudsters say", a quote, a colon or a cut-off sentence all mean no trust.
_ADDRESS = r"[\w.+-]*@[a-z0-9.-]+\.[a-z]{2,}"
_ADDRESSES = re.compile(
    rf"{_ADDRESS}(?:\s*(?:[,/]|\bor\b|\band\b)\s*(?:(?:or|and)\s+)?{_ADDRESS})*", re.IGNORECASE)
_REAL = "(?:official|genuine|authentic|legitimate)"
_ONLY = "(?:only|always|exclusively|solely)"


def _own_mail_domains(text, official):
    """Mail domains that a page on the official site clearly calls the company's own."""
    named = []

    def number(match):
        named.append(re.findall(r"@([a-z0-9.-]+)", match.group(0).lower()))
        return f"\0{len(named) - 1}\0"

    text = _ADDRESSES.sub(number, " ".join(text.replace("\0", " ").split()))
    brand = "[ -]?".join(domains.label(official).replace("-", ""))
    kind = rf"(?:{brand}|hr|job|recruitment|employment|internship|interview|company|corporate|e-?mail|mail|offer)"
    mail = (rf"(?:{kind} )*(?:e-?mails?|mails?|messages?|communications?|offers?|letters?|invitations?|"
            r"recruiters?|domains?|address(?:es)?|ids?)")
    mails = rf"{mail}(?:(?:,|,? and|,? or) {mail})*"
    address = r"\0(\d+)\0"
    forms = (
        # "All genuine offers come only from @x.in", "Our official email is hr@x.in"
        (rf"(?:(?:all|any|only|the|our) )*(?:{brand} )?(?:{_REAL}|our(?=.* {_ONLY} )) {mails} "
         rf"(?:(?:is|are|will be)(?: {_ONLY})?(?: sent| issued)?|(?:will )?(?:come|end)s?)(?: {_ONLY})?"
         rf"(?: (?:from|with|in|via|by|at))?(?: (?:the|our|{_REAL}|{mail}))* {address}(?: only)?"),
        # "Only emails from @x.in are genuine"
        rf"(?:(?:all|any|only|the|our) )*{mails} (?:from|with|ending (?:with|in)) {address} are (?:the only )?{_REAL}",
        # "Report fake offers to help@x.in"
        rf"(?:(?:please|kindly) )?report (?:any |all |such )*(?:fake|fraudulent|suspicious|scam|fraud)(?: {mails})? to {address}",
    )
    found = {domain for group in named for domain in group if domain == official}
    for sentence in re.split(r"(?:(?<=[a-z]{4}[.!])|(?<=\0[.!])) (?=[A-Z])", text):
        for form in forms:
            match = re.fullmatch(form + "[.!]?", sentence.lower())
            if match and sentence[0].isupper():  # a small letter means that the start was cut off
                found.update(named[int(match.group(1))])
    return found


def _items(data, *keys):
    for key in keys:
        value = data.get(key, [])
        if isinstance(value, list):
            return value
    return []


def _source(item, engine="google"):
    url = item.get("link") or item.get("website") or item.get("url")
    return [Source(item.get("title", "Search result"), url, engine,
                   item.get("snippet", ""))] if url else []


def _mentions(item, company):
    text = (item.get("title", "") + " " + item.get("snippet", "")).lower()
    return any(token in text for token in domains.company_tokens(company))


def footprint(ctx):
    company = ctx.offer.company
    data = ctx.tools.web_json(company)
    organic = _items(data, "organic_results")
    kg = data.get("knowledge_graph") or {}
    findings = []
    if kg:
        findings.append(Finding("footprint", Severity.POSITIVE, "Company has a web presence",
                                f'{kg.get("title", company)}: {kg.get("type", "knowledge graph")}',
                                _source(kg)))
    website = kg.get("website", "")
    if website and domains.domain_matches_company(website, company):
        ctx.official_domain = domains.registrable(website)
    if not ctx.official_domain:
        for item in organic:
            domain = domains.registrable(item.get("link", ""))
            if domain and not domains.is_third_party(domain) and domains.domain_matches_company(domain, company):
                ctx.official_domain = domain
                break
    matching = [item for item in organic if _mentions(item, company)]
    for item in organic:
        if domains.registrable(item.get("link", "")) in domains.REGISTRY_MIRRORS and _mentions(item, company):
            findings.append(Finding("footprint", Severity.POSITIVE, "Public company registration record",
                                    "A registry mirror lists the company.", _source(item)))
            break
    if len(matching) < 2:
        findings.append(Finding("footprint", Severity.HIGH, "Almost no web footprint",
                                "Fewer than two web results mention the company."))
    ctx.footprint_size = "large" if kg or len(matching) >= 6 else ("small" if matching else "none")
    for item in organic:
        if (ctx.official_domain and domains.registrable(item.get("link", "")) == ctx.official_domain
                and _SCAM.search(item.get("title", "") + " " + item.get("snippet", ""))):
            findings.append(Finding("footprint", Severity.INFO,
                                    "The company publishes a recruitment fraud advisory",
                                    item.get("snippet", ""), _source(item)))
            ctx.advisory_domains |= _own_mail_domains(item.get("snippet", ""), ctx.official_domain)
    return findings


def domain_consistency(ctx):
    if not ctx.official_domain:
        return []
    findings = []
    values = [(d, True) for d in ctx.offer.email_domains]
    values += [(domains.registrable(u), False) for u in ctx.offer.urls]
    for domain, email in dict.fromkeys(values):
        if domains.is_free_mail(domain) or domains.is_third_party(domain):
            continue
        if domain in {ctx.official_domain, *ctx.advisory_domains}:
            if email:
                findings.append(Finding("domain_consistency", Severity.POSITIVE,
                                        "Recruiter uses the official domain", domain))
        elif domains.is_lookalike(domain, ctx.official_domain, ctx.offer.company):
            findings.append(Finding("domain_consistency", Severity.CRITICAL,
                                    "Domain imitates the company", domain))
            ctx.suspicious_domains.add(domain)
        elif email:
            findings.append(Finding("domain_consistency", Severity.MEDIUM,
                                    "Recruiter domain is not the company's", domain))
            ctx.suspicious_domains.add(domain)
    return findings


def scam_reports(ctx):
    company = ctx.offer.company
    data = ctx.tools.web_json(f'"{company}" scam OR fraud OR fake job offer')
    hits = [item for item in _items(data, "organic_results") if _mentions(item, company)
            and _SCAM.search(item.get("title", "") + " " + item.get("snippet", ""))]
    if not hits:
        return []
    complaint = [i for i in hits if domains.registrable(i.get("link", "")) in domains.COMPLAINT_SITES]
    sources = list(chain.from_iterable(_source(i) for i in (complaint + [i for i in hits if i not in complaint])[:4]))
    if ctx.footprint_size == "large":
        ctx.impersonation_risk = True
        return [Finding("scam_reports", Severity.MEDIUM,
                        "Scammers commonly impersonate this company", f"{len(hits)} matching reports.", sources)]
    return [Finding("scam_reports", Severity.HIGH if len(hits) >= 2 else Severity.MEDIUM,
                    "Complaints name this company", f"{len(hits)} matching reports.", sources)]


def news(ctx):
    data = ctx.tools.news_json(f"{ctx.offer.company} job scam")
    hits = [i for i in _items(data, "news_results") if _mentions(i, ctx.offer.company)
            and _SCAM.search(i.get("title", "") + " " + i.get("snippet", ""))]
    if not hits:
        return []
    positive = any(f.check == "domain_consistency" and f.severity == Severity.POSITIVE
                   for f in ctx.findings)
    severity = Severity.INFO if ctx.footprint_size == "large" and positive else Severity.MEDIUM
    return [Finding("news", severity, "News reports a related job scam",
                    hits[0].get("snippet", ""), list(chain.from_iterable(_source(i, "google_news") for i in hits[:4])))]


# A page can name a contact to warn about it. It only counts as the company's own when it is listed on
# the contact page or called official in a complete sentence, and nothing else shown there raises a doubt.
_DOUBT = re.compile(
    r"\b(?:no|not|never|cannot|nobody|none|without|wrong|false\w*|bogus|hoax\w*|stop\w*|avoid\w*|ignor\w*|"
    r"block\w*|report\w*|warn\w*|alert\w*|caution\w*|careful|vigilan\w*|suspicious|suspect\w*|unauthori[sz]ed|"
    r"unknown|unofficial|unrelated|previous\w*|stranger\w*|impersonat\w*|impost\w*|pretend\w*|pos(?:e|es|ed|ing)|claim\w*|"
    r"mis(?:us|lead|led|rep)\w*|abus\w*|dece[ip]\w*|phish\w*|spam\w*|spoof\w*|illegal\w*|police|cyber\w*|"
    r"victim\w*|trick\w*|dup(?:e|ed|es|ing)|say|says|said|told|wrote|receiv\w*|former\w*)\b|"
    r"n[’']t\b|[\u0900-\u0dff]", re.IGNORECASE)
_LABEL = (r"(?:(?:contact|call|phone|reach|whatsapp|e-?mail|write to|mail)(?: (?:us|hr))?(?: (?:at|on))?|"
          r"(?:(?:hr|office|contact|phone|mobile|whatsapp|e-?mail) )?(?:hr|contact|phone|mobile|mob|tel|telephone|"
          r"helpline|e-?mail|number|address|id))\.? ?[:–-]? ?")
# <1> stands for the contact in question and <2> for any other one. A small first letter means that the
# start of the sentence was cut off.
_LISTED = re.compile(rf"(?:^|(?<!\.)[.!?;|·•] ?)(?-i:(?=[A-Z])){_LABEL}(?:<2>[ ,/|;·•&]{{1,3}}(?:{_LABEL})?)*"
                     rf"<1> ?(?:$|\.(?!\.)|[;|·•]|[,/&]? ?(?:{_LABEL})?<2>)", re.IGNORECASE)
_OFFICIAL = re.compile(
    r"(?:^|(?<!\.)\. )Our (?:only )?official (?:(?:HR|recruitment|hiring|careers?) )?"
    r"(?:contact|phone|mobile|WhatsApp|e-?mail)(?: (?:number|address|id))? is <1>\.(?!\.)")


def _company_lists(item, contact, digits):
    """Whether a page on the official site gives this contact as the company's own."""
    text = " ".join(re.sub("[<>]", " ", item.get("snippet", "")).split())
    text = re.sub(r"\bno(?=\.? ?[:–-]? ?[\d+(])\.?", "number", text, flags=re.IGNORECASE)
    title, url = item.get("title", ""), urlsplit(item.get("link", ""))
    shown = f"{title} {text} {re.sub('[-_/]', ' ', url.path)}"
    if _DOUBT.search(shown) or _SCAM.search(shown):
        return False
    if "@" in contact:
        text = re.sub(rf"(?<![\w.+-]){re.escape(contact)}(?![\w-]|\.\w)", "<1>", text, flags=re.IGNORECASE)
    else:
        number = "[ -]?".join(digits)
        text = re.sub(rf"(?<![\w+-])(?<!\d )(?:\(?\+?91\)?[ -]?|0)?{number}(?![\w-]| ?\d)", "<1>", text)
    text = re.sub(rf"(?<![\w.+-]){_ADDRESS}|(?<!\w)\+?\(?\d[\d ()-]{{6,15}}\d(?!\w)", "<2>", text)
    on_contact_page = (re.search(r"/contact(?:[-_]?us)?(?:\.\w+)?/?$", url.path, re.IGNORECASE)
                       or re.search(r"(?:^|[|–—-] )contact(?: us)?(?:$| [|–—-])", title, re.IGNORECASE))
    return bool(_OFFICIAL.search(text) or (on_contact_page and _LISTED.search(text)))


def contact_trace(ctx):
    contacts = ctx.offer.phones[:1] + [e for e in ctx.offer.emails if domains.is_free_mail(e.split("@")[-1])][:1]
    findings = []
    for contact in contacts:
        digits = re.sub(r"\D", "", contact)
        if contact.startswith("+91") and len(digits) == 12:
            digits = digits[2:]
        query = (f'"{digits[:5]} {digits[5:]}" OR "{digits}"'
                 if len(digits) == 10 else f'"{contact}"')
        data = ctx.tools.web_json(query)
        listed = None
        for item in _items(data, "organic_results"):
            text = item.get("title", "") + " " + item.get("snippet", "")
            if _SCAM.search(text):
                if not listed:
                    findings.append(Finding("contact_trace", Severity.HIGH,
                                            "This contact appears in scam reports", contact, _source(item)))
                listed = None
                break
            if (not listed and ctx.official_domain
                    and domains.registrable(item.get("link", "")) == ctx.official_domain
                    and _mentions(item, ctx.offer.company) and _company_lists(item, contact, digits)):
                listed = item
        if listed:
            findings.append(Finding("contact_trace", Severity.POSITIVE,
                                    "Contact appears on the company website", contact, _source(listed)))
    return findings


def office_maps(ctx):
    data = ctx.tools.maps_json(ctx.offer.company, location=ctx.offer.city or ctx.offer.address)
    matches = [i for i in _items(data, "local_results") if _mentions(i, ctx.offer.company)]
    if matches:
        item = matches[0]
        detail = f'Rating {item.get("rating", "unknown")}, {item.get("reviews", "unknown")} reviews.'
        return [Finding("office_maps", Severity.POSITIVE, "Company has a Maps listing",
                        detail, _source(item, "google_maps"))]
    if ctx.offer.address:
        return [Finding("office_maps", Severity.MEDIUM,
                        "No Google Maps listing matches the stated office", ctx.offer.address)]
    return []


_SALARY = re.compile(r"(\d+(?:\.\d+)?)\s*(k|l|lpa|lakhs?|lacs?)?\b")


def _salary_max(text):
    """Highest figure in a listing's salary text, as rupees per month."""
    low = text.lower().replace(",", "")
    found = _SALARY.findall(low)
    if not found:
        return None
    amount = max(float(number) * (1000 if unit == "k" else 100000 if unit else 1) for number, unit in found)
    period = next((p for p in ("month", "year", "week", "day", "hour") if p in low), None)
    if period is None:  # Pay quoted in lakhs is yearly unless it says otherwise.
        period = "year" if "annum" in low or any(unit.startswith("l") for _, unit in found) else "month"
    return Money(text, amount, period).monthly_inr


def job_listing(ctx):
    data = ctx.tools.jobs(f"{ctx.offer.role} {ctx.offer.company}")
    matches = [i for i in _items(data, "jobs_results") if any(
        token in i.get("company_name", "").lower() for token in domains.company_tokens(ctx.offer.company))]
    if not matches:
        return [Finding("job_listing", Severity.LOW, "Role was not found in public listings",
                        "This is a weak signal; many genuine roles are not indexed.")]
    item = matches[0]
    sources = _source(item, "google_jobs")
    for option in item.get("apply_options", []):
        sources += _source(option, "google_jobs")[:1]
        if sources:
            break
    findings = [Finding("job_listing", Severity.POSITIVE, "Role is publicly listed",
                        f'Listed via {item.get("via", "unknown")}.', sources)]
    salary = _salary_max(item.get("detected_extensions", {}).get("salary", ""))
    if salary and ctx.offer.offered_monthly_inr and ctx.offer.offered_monthly_inr > 3 * salary:
        findings.append(Finding("job_listing", Severity.HIGH,
                                "Offered pay is far above public listings",
                                f"Offer: ₹{ctx.offer.offered_monthly_inr:,.0f}/month; listing max: ₹{salary:,.0f}/month.", sources))
    return findings


def domain_probe(ctx, domain=None):
    domain = domain or next(iter(ctx.suspicious_domains), None)
    if not domain:
        return []
    data = ctx.tools.web_json(f'"{domain}"')
    items = _items(data, "organic_results")
    hits = [i for i in items if _SCAM.search(i.get("title", "") + " " + i.get("snippet", ""))]
    if hits:
        return [Finding("domain_probe", Severity.HIGH, "Domain appears in scam reports",
                        domain, list(chain.from_iterable(_source(i) for i in hits[:4])))]
    if not items:
        return [Finding("domain_probe", Severity.HIGH, "Domain has no independent presence", domain)]
    return []
