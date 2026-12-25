"""Deterministic warning signs in offer text."""

from __future__ import annotations

import re

from .domains import SHORTENERS, host_of, is_free_mail, registrable
from .models import Finding, Offer, Severity

_SECRET_TITLE = "Requests secret payment credentials"
_RULES = [
    ((r"(?:like videos|youtube likes?|rate (?:products?|hotels?)|prepaid tasks?|review tasks?|"
      r"crypto investment|invest in crypto|usdt|telegram tasks?|commission per task|task commission)"), Severity.CRITICAL,
     "Task scam wording", re.IGNORECASE),
    (r"\b(?:OTP|UPI\s*PIN|CVV)\b", Severity.CRITICAL, _SECRET_TITLE, re.IGNORECASE),
    (r"\b(?:[Aa]adhaar|PAN card|PAN\b|[Bb]ank details|[Bb]ank account)", Severity.MEDIUM,
     "Requests sensitive identity or bank details", 0),
    (r"(?:no interview|direct joining|without interview|selected based on your profile)",
     Severity.HIGH, "Promises selection without an interview", re.IGNORECASE),
    ((r"(?:within \d+ hours|today only|limited seats|last chance|offer expires today|"
      r"urgent(?:ly)? (?:confirm|pay|reply))"),
     Severity.MEDIUM, "Pressures you to act quickly", re.IGNORECASE),
]

# An OTP, UPI PIN or CVV in an offer is a critical warning, unless every mention is plain advice to
# keep it private: "Infosys never asks for OTP", "do not share your OTP with anyone". The patterns
# accept whole sentences made of known words only. Any other wording ("... except our HR") still warns.
_SECRET_NAME = r"(?:OTP|UPI\s*PIN|CVV)"
_SECRET = re.compile(rf"\b{_SECRET_NAME}\b", re.IGNORECASE)
_ITEM = (rf"(?:(?:your|any|an?|the)\s+)?(?:{_SECRET_NAME}|PIN|passwords?|money|fees?|payments?|"
         r"bank\s+details|card\s+(?:details|number))")
_ITEMS = rf"{_ITEM}(?:\s*(?:[,/&]|(?:or|and)\b)\s*(?:(?:or|and)\s+)?{_ITEM})*"
_NEVER = (r"(?:never|(?:do|does|will|should|must)\s+not|(?:do|does|wo|should|must)n['\u2019]?t)"
          r"(?:\s+ever)?")
_GIVE = r"(?:share|disclose|reveal|give|send|tell|provide)"
_PEOPLE = r"(?:you|candidates|applicants|anyone|anybody)"
_ADVICE = re.compile(
    r"(?:^|(?<=[.!?;:,()\n]))[^\S\n]*(?:[-*\u2022]\s*)?(?:"
    # "<company> never asks (you) for ..."
    r"(?:(?!(?:if|unless|until|till|because|as|since|when|who|why|but|except|only|not|never|send|share|"
    r"give|tell|forward|reply|submit|enter|type|read|code|pay|OTP|UPI|PIN|CVV)\b)[\w&'\u2019-]{1,40}[^\S\n]+){0,10}"
    rf"{_NEVER}\s+(?:ask|request|require|need|demand)s?(?:\s+{_PEOPLE})?(?:\s+for|\s+to\s+{_GIVE})?"
    # "(please) never share ..."
    r"|(?:(?:please|kindly|you|candidates|applicants|should|must|also|and|note|that)[^\S\n]+){0,5}"
    rf"{_NEVER}\s+{_GIVE}(?:\s+anyone)?"
    rf")\s+{_ITEMS}"
    rf"(?:\s+(?:with|to|from|by|over|on|at|during)\s+(?:{_PEOPLE}|(?:the\s+)?(?:phone|call|email|sms|"
    r"whatsapp)|any\s+(?:stage|time|point)))*"
    r"[^\S\n]*(?=[.!;)\n]|$)",
    re.IGNORECASE,
)
# Next to such advice, a request can avoid naming the OTP: "Send it to HR", "tell him the code".
_ASK = r"(?:send|share|give|tell|forward|provide|submit|enter|type|reply|read|whatsapp|text)"
_CODE = r"(?:(?<!pin )(?:pass)?code|password|\d[\s-]?digit|one[\s-]time)"
_HAND_OVER = (rf"\b(?:{_ASK}\s+(?:it|them|this|that|to|with)|"
              r"(?:collect|need|asks?(?:\s+you)?\s+for)\s+(?:it|them|this|that))\b")
_INDIRECT = re.compile(
    rf"\0[\s.!?;)]*[^.!?;\n\0]{{0,80}}{_HAND_OVER}"
    rf"|{_HAND_OVER}[^.!?;\n\0]{{0,80}}[\s.!?;]*\0"
    rf"|\b{_ASK}\b[^.!?\n\0]{{0,60}}\b{_CODE}\b|\b{_CODE}\b[^.!?\n\0]{{0,60}}\b{_ASK}\b",
    re.IGNORECASE,
)


def _secret_request(text: str) -> re.Match | None:
    rest = _ADVICE.sub("\0", text)
    return _SECRET.search(rest) or _INDIRECT.search(rest)


def text_findings(offer: Offer) -> list[Finding]:
    findings = []

    def add(severity, title, phrase):
        findings.append(Finding("text", severity, title, f'Matched: "{phrase}"'))

    if offer.fees or offer.fee_sentences:
        add(Severity.CRITICAL, "Asks you to pay before joining",
            offer.fee_sentences[0] if offer.fee_sentences else offer.fees[0].text)
    for pattern, severity, title, flags in _RULES:
        match = re.search(pattern, offer.raw_text, flags)
        if match and title == _SECRET_TITLE:
            match = _secret_request(offer.raw_text)
        if match:
            add(severity, title, match.group(0).strip("\0 .!;)\n"))
    free = next((e for e in offer.emails if is_free_mail(e.split("@")[-1])), None)
    if free and offer.company:
        add(Severity.HIGH, "Recruiter uses free mail while claiming a company", free)
    if offer.messaging_apps:
        add(Severity.MEDIUM, "Uses messaging apps as the main channel",
            ", ".join(offer.messaging_apps))
    role_text = " ".join(filter(None, [offer.role, offer.raw_text])).lower()
    for pay in offer.pay:
        unrealistic = ((pay.period == "day" and pay.amount_inr >= 1500 or
                        pay.period == "week" and pay.amount_inr >= 10000) and
                       re.search(r"work.from.home|part.time|data entry", role_text)
                       or pay.monthly_inr is not None and pay.monthly_inr >= 100000 and
                       re.search(r"\bintern(?:s|ships?)?\b|fresher|data entry", role_text))
        if unrealistic:
            add(Severity.HIGH, "Offered pay is unusually high", pay.text)
            break
    for url in [*offer.urls, *re.findall(r"\b(?:bit\.ly|tinyurl\.com|cutt\.ly|rb\.gy|t\.ly|shorturl\.at|is\.gd)/\S+", offer.raw_text, re.IGNORECASE)]:
        if registrable(host_of(url)) in SHORTENERS:
            add(Severity.LOW, "Uses a shortened URL", url)
            break
    return findings
