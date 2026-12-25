"""Offline behavior tests using fictional search responses."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from sachet import checks, domains, scoring
from sachet.extract import CITIES, extract, extract_city
from sachet.gateway import BudgetExceeded, MissingFixture, NoApiKey, SerpGateway
from sachet.models import Finding, Money, Offer, Severity, Source
from sachet.planner import Agent, Investigation
from sachet.redflags import text_findings
from sachet.tools import build_tools

FIXTURES = Path(__file__).parent / "fixtures" / "synthetic"
COMPANY = "Kavera Analytics Pvt Ltd"
SECRET = "Requests secret payment credentials"


def gateway():
    return SerpGateway(replay_dir=FIXTURES, cache_dir=None)


def context(offer=None):
    gw = gateway()
    offer = offer or Offer("", company=COMPANY, role="Analyst", city="Pune",
                           address="Office: Pune", emails=["hr@kavera-analytics.in"])
    return Investigation(offer, build_tools(gw), gw)


def test_extraction_money_phone_company():
    offer = extract("Company: Kavera Analytics Pvt Ltd\nRole: Analyst\nSalary ₹30,000 per month. "
                    "Pay registration fee ₹2,000. Call +91 98765 43210")
    assert offer.company == COMPANY
    assert offer.phones == ["+91 98765 43210"]
    assert offer.offered_monthly_inr == 30000
    assert offer.fees[0].amount_inr == 2000


@pytest.mark.parametrize("text, role", [
    ("You are selected for the role of Software Engineer with Wipro Limited", "Software Engineer"),
    ("We offer you the position of Data Analyst Intern at Zeta Labs.", "Data Analyst Intern"),
    ("Role: Engineering Manager\nCity: Pune", "Engineering Manager"),
    ("Role: Analyst", "Analyst"),
])
def test_role_is_not_cut_inside_a_word(text, role):
    assert extract(text).role == role


def test_long_blank_gap_is_read_quickly():
    start = time.monotonic()
    offer = extract("Hello" + "\n" * 20000 + "Company: Acme\n\n  Address: 5 Lake Road, Pune")
    assert (offer.company, offer.address) == ("Acme", "5 Lake Road, Pune")
    assert time.monotonic() - start < 2  # takes about 15 seconds if every blank line rescans the rest


@pytest.mark.parametrize("text", ["7" * 20_000, "111," * 5_000, "11," * 6_700],
                         ids=["digits", "groups of three", "groups of two"])
def test_long_runs_of_digits_do_not_stall_the_extractor(text):
    start = time.process_time()  # own CPU time, so other programs on the machine do not count
    offer = extract(f"Salary {text} end\nStipend ₹12,34,567 per month")
    assert time.process_time() - start < 2  # 8 to 20 seconds if every digit rescans the rest
    assert [(m.amount_inr, m.period) for m in offer.pay][-1] == (1234567, "month")


def test_every_city_is_read_as_itself():
    assert {c: extract_city(f"Our office is in {c}, India") for c in CITIES} == {c: c for c in CITIES}


def test_domains():
    assert domains.registrable("https://jobs.example.co.in/a") == "example.co.in"
    assert domains.is_free_mail("gmail.com")
    assert domains.domain_matches_company("kavera-analytics.in", COMPANY)
    assert domains.is_lookalike("kavera-analytics-careers.in", "kavera-analytics.in", COMPANY)
    assert domains.is_third_party("linkedin.com")


def test_redflags():
    offer = extract("Company: Zyntrix Careers Hub\nDirect joining today only. "
                    "Like videos for commission per task on Telegram. Send OTP and pay ₹500 fee. "
                    "Email zyntrix@gmail.com. Work from home ₹2,000 per day. Visit bit.ly/join")
    findings = text_findings(offer)
    titles = {f.title for f in findings}
    assert "Asks you to pay before joining" in titles
    assert "Task scam wording" in titles
    assert "Requests secret payment credentials" in titles
    assert "Recruiter uses free mail while claiming a company" in titles
    assert "Offered pay is unusually high" in titles
    assert "Uses a shortened URL" in titles


@pytest.mark.parametrize("text, flagged", [
    ("Senior Engineer in our international team. Salary ₹1,50,000 per month.", False),
    ("Internal audit lead. Salary ₹1,50,000 per month.", False),
    ("Summer internship. Stipend ₹1,50,000 per month.", True),
    ("Hiring interns! Stipend ₹1,50,000 per month.", True),
])
def test_high_pay_rule_is_for_interns_not_international(text, flagged):
    titles = {f.title for f in text_findings(extract(text))}
    assert ("Offered pay is unusually high" in titles) == flagged


@pytest.mark.parametrize("text", [
    "Infosys never asks for OTP.",
    "Infosys never asks for OTP",
    "Please note that Kavera Analytics will never ask you for your OTP, UPI PIN or CVV.",
    "We do not ask candidates to share an OTP or bank details over phone.",
    "Our HR team won't ask for money, bank details or OTP at any stage.",
    "Do not share your OTP with anyone.",
    "Dear candidate, please never share your OTP or password with anyone.\nRegards, HR",
    "Don\u2019t share your CVV/OTP with anyone! Role: Analyst",
])
def test_advice_to_keep_an_otp_private_is_not_a_warning(text):
    assert SECRET not in {f.title for f in text_findings(extract(text))}


@pytest.mark.parametrize("text", [
    "Send OTP to confirm your seat.",
    "Never share this; send your OTP to 98765 43210.",
    "Never share this, send your OTP to HR.",
    "Never share this message send your OTP to HR",
    "Never share your OTP with anyone except our HR team.",
    "Do not share your OTP with anyone but our HR executive.",
    "Do not share your OTP with others, only with HR.",
    "Never share your OTP with anyone. Send it to our HR on WhatsApp.",
    "Never share your OTP with anyone.\nOur HR will call, tell him the code you receive.",
    "Infosys never asks for OTP. Reply with your OTP to confirm joining.",
    "We never ask for money, just your OTP.",
    "We never ask for bank details, share your OTP to confirm.",
    "We do not ask for OTP twice.",
    "Your offer is cancelled if you do not share your OTP.",
    "We reject candidates who do not share OTP.",
    "You did not share your OTP.",
    "Do not forget to share your OTP.",
    "Do not hesitate to send the OTP.",
    "Never refuse to share your OTP.",
    "Do not tell anyone, your OTP is needed.",
    "Do not ask questions, share your OTP.",
    "We never ask candidates, share your OTP",
    "Never share your\nOTP: send to 98765 43210",
    "OTP is required and Infosys never asks for OTP.",
    "Send it to HR when it comes. Never share your OTP with anyone.",
    "Do not share your OTP with anyone. Our HR will call and ask you for it.",
])
def test_request_for_an_otp_still_warns_next_to_a_negative(text):
    found = [f for f in text_findings(extract(text)) if f.title == SECRET]
    assert [f.severity for f in found] == [Severity.CRITICAL]


def test_gateway_replay_and_urls():
    gw = gateway()
    result = gw.search({"engine": "google", "q": COMPANY})
    assert result["knowledge_graph"]["title"] == COMPANY
    assert "https://kavera-analytics.in/careers" in gw.seen_urls
    assert gw.calls[0].cached and gw.calls[0].results == 6
    assert gw.remaining == 10
    with pytest.raises(MissingFixture):
        gw.search({"engine": "google", "q": "No such fixture"})


def test_gateway_budget_cache_and_redaction(tmp_path, monkeypatch):
    class FakeClient:
        def __init__(self, api_key):
            assert api_key == "secret"

        def search(self, params):
            return {"search_metadata": {"json_endpoint": "https://api.test/?key=secret",
                                        "html_endpoint": "https://api.test/html"},
                    "organic_results": [{"link": "https://example.org/a"}]}

    import serpapi

    monkeypatch.setattr(serpapi, "Client", FakeClient)
    gw = SerpGateway(api_key="secret", budget=1, cache_dir=tmp_path, record_dir=tmp_path / "records")
    query = {"engine": "google", "q": "one"}
    gw.search(query)
    gw.search(query)
    assert gw.calls[1].cached
    assert gw.remaining == 0
    assert "secret" not in next(tmp_path.glob("*.json")).read_text()
    assert list((tmp_path / "records").glob("*.json"))
    with pytest.raises(BudgetExceeded):
        gw.search({"engine": "google", "q": "two"})
    with pytest.raises(NoApiKey):
        SerpGateway(api_key=None, cache_dir=None).search({"engine": "google", "q": "x"})


def test_unwritable_cache_keeps_the_search_result(tmp_path, monkeypatch):
    class Client:
        def __init__(self, api_key):
            pass

        def search(self, params):
            return {"organic_results": [{"link": "https://example.org/a"}]}

    import serpapi

    monkeypatch.setattr(serpapi, "Client", Client)
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    gw = SerpGateway(api_key="x", cache_dir=blocker / "cache")
    assert gw.search({"engine": "google", "q": "one"})["organic_results"]
    assert gw.calls[0].ok


def test_footprint_and_domain_consistency():
    ctx = context()
    found = checks.footprint(ctx)
    assert ctx.official_domain == "kavera-analytics.in"
    assert ctx.footprint_size == "large"
    assert "kavera-analytics.in" in ctx.advisory_domains
    assert any(f.title == "Public company registration record" for f in found)
    assert any(f.title == "The company publishes a recruitment fraud advisory" for f in found)
    assert checks.domain_consistency(ctx)[0].severity == Severity.POSITIVE
    ctx.offer.emails = ["hr@kavera-analytics-careers.in"]
    assert checks.domain_consistency(ctx)[0].severity == Severity.CRITICAL


def test_scam_reports_news_and_contact():
    ctx = context()
    checks.footprint(ctx)
    assert checks.scam_reports(ctx)[0].severity == Severity.MEDIUM
    assert ctx.impersonation_risk
    ctx.offer.phones = ["+91 98765 43210"]
    assert checks.contact_trace(ctx)[0].severity == Severity.HIGH
    ctx.findings = checks.domain_consistency(ctx)
    assert checks.news(ctx)[0].severity == Severity.INFO
    scam = context(Offer("", company="Zyntrix Careers Hub"))
    checks.footprint(scam)
    assert scam.footprint_size == "none"
    assert checks.scam_reports(scam)[0].severity == Severity.HIGH


def searches(ctx, *results):
    """Answer every web search of this investigation with the given (title, link, snippet) rows."""
    rows = [{"title": t, "link": link, "snippet": s} for t, link, s in results]
    ctx.tools.web_json = lambda query: {"organic_results": rows}
    ctx.tools.news_json = lambda query: {"news_results": rows}


@pytest.mark.parametrize("word", ["scams", "frauds", "complaints", "cheats", "fakes", "Scam",
                                  "scammers", "scammer", "scammed", "fraudulent", "fraudster", "Fraudsters",
                                  "cheated", "Cheating", "scamming", "fraudulently", "name used fraudulently",
                                  "cheated in the name of a job", "stop cheating freshers"])
def test_scam_reports_are_found_in_every_form_of_the_word(word):
    ctx = context()
    ctx.offer.phones = ["+91 98765 43210"]
    searches(ctx, (f"Kavera {word}", "https://voxya.com/kavera", "98765 43210"))
    assert checks.scam_reports(ctx)
    assert checks.news(ctx)
    assert checks.contact_trace(ctx)[0].severity == Severity.HIGH
    assert checks.domain_probe(ctx, "kavera-jobs.in")[0].title == "Domain appears in scam reports"


@pytest.mark.parametrize("word", ["scamper", "Scampi", "defrauded", "antifraud", "unfaked",
                                  "stops fraudulent transactions", "blocks fraudulent payments",
                                  "blocks fraudulently used bank cards", "detects cheating in online exams",
                                  "anti-cheating tools", "cheating prevention", "makes exam cheating harder",
                                  "news: students cheated in the entrance exam"])
def test_other_words_are_not_scam_reports(word):
    ctx = context()
    searches(ctx, (f"Kavera {word}", "https://voxya.com/kavera", "Review"))
    assert not checks.scam_reports(ctx)


def test_page_listing_scams_does_not_make_a_domain_official():
    ctx = context()
    searches(ctx, ("Kavera recruitment scams", "https://kavera-analytics.in/alerts",
                   "Offers are sent from hr@kavera-analytics-careers.in"))
    checks.footprint(ctx)
    ctx.offer.emails = ["hr@kavera-analytics-careers.in"]
    assert checks.domain_consistency(ctx)[0].severity == Severity.CRITICAL


CONTACTS = [("98765 43210", {"phones": ["+91 98765 43210"]}),
            ("kavera.hr@gmail.com", {"emails": ["kavera.hr@gmail.com"]})]


def contact_findings(shown, fields, *pages):
    """Trace a contact that search finds on these (title, path or link, snippet) pages."""
    ctx = context(Offer("", company=COMPANY, **fields))
    ctx.official_domain = "kavera-analytics.in"
    searches(ctx, *((title, "https://kavera-analytics.in" + link if link.startswith("/") else link,
                     snippet.format(c=shown)) for title, link, snippet in pages))
    return [(f.severity, f.title) for f in checks.contact_trace(ctx)]


@pytest.mark.parametrize("shown, fields", CONTACTS, ids=["phone", "free mail"])
@pytest.mark.parametrize("title, path, snippet", [
    ("Kavera notice", "/notice", "Do not answer calls or mails from {c}."),
    ("Kavera notice", "/notice", "{c} is not ours."),
    ("Kavera notice", "/notice", "We have no link to {c}. Please ignore it."),
    ("Kavera notice", "/notice", "Candidates were contacted from {c} in our name."),
    ("Kavera notice", "/notice", "They say: Our official HR contact is {c}."),
    ("Kavera notice", "/notice", "Do not believe that ... Our official HR contact is {c}."),
    ("Kavera notice", "/notice", "Our official HR contact is {c} ... is what they write."),
    ("Kavera notice", "/notice", "People are misled. Our official HR contact is {c}."),
    ("Kavera notice", "/notice", "Contact: {c}"),
    ("Kavera notice", "/notice", "Home. Careers. Investors."),
    ("Contact us | Kavera Analytics", "/contact-us", "Phone: 020 2545 1000. Home. Careers."),
    ("Contact us | Kavera Analytics", "/contact-us", "Blocked by us. Contact: {c}"),
    ("Contact us | Kavera Analytics", "/contact-us", "Candidates were contacted from {c} in our name."),
    ("Contact us | Kavera Analytics", "/contact-us", "Phone: 1{c}5, Email: x{c}"),
    ("Contact us | Kavera Analytics", "/contact-us", "Unofficial contact: {c}"),
    ("Contact us | Kavera Analytics", "/contact-us", "contact: {c}. Home. Careers."),
    ("Contact us | Kavera Analytics", "/contact-us", "Contact: {c} ... is used by other people."),
    ("Contact us | Kavera Analytics", "/contact-us", "Email: hr@kavera-analytics.in.Other people's contact: {c}"),
])
def test_contact_gets_no_good_mark_when_the_page_does_not_vouch_for_it(shown, fields, title, path, snippet):
    assert contact_findings(shown, fields, (title, path, snippet)) == []


@pytest.mark.parametrize("shown, fields", CONTACTS, ids=["phone", "free mail"])
@pytest.mark.parametrize("title, path, snippet", [
    ("Contact us | Kavera Analytics", "/reach", "Head office, Pune 411001. Contact: {c}. Open 9 to 6."),
    ("Kavera Analytics - Contact Us", "/reach", "Contact HR: {c}"),
    ("Kavera Analytics", "/contact", "Contact us at {c}"),
    ("Kavera Analytics careers", "/careers", "We are hiring. Our official HR contact is {c}."),
])
def test_contact_the_company_lists_gets_a_good_mark(shown, fields, title, path, snippet):
    assert contact_findings(shown, fields, (title, path, snippet)) == [
        (Severity.POSITIVE, "Contact appears on the company website")]


@pytest.mark.parametrize("shown", ["9876543210", "+91 98765 43210", "+91-98765-43210", "(+91) 9876543210", "09876543210"])
def test_listed_phone_is_recognised_however_it_is_written(shown):
    assert contact_findings(shown, CONTACTS[0][1], ("Contact Kavera", "/contact", "Phone No.: {c}")) == [
        (Severity.POSITIVE, "Contact appears on the company website")]


def test_scam_report_elsewhere_removes_the_good_mark():
    listed = ("Contact us | Kavera Analytics", "/contact-us", "Contact: {c}")
    report = ("Scam call", "https://voxya.com/x", "Paid a deposit to {c}")
    assert contact_findings(*CONTACTS[0], listed, report) == []
    assert contact_findings(*CONTACTS[0], report, listed)[0][0] == Severity.HIGH


def recruiter_domain_after_reading(snippet, title="Kavera recruitment fraud alert"):
    """Check an offer from kavera-hiring.in after the company's own page said this."""
    ctx = context(Offer("", company=COMPANY, emails=["hr@kavera-hiring.in"]))
    searches(ctx, ("Kavera Analytics", "https://kavera-analytics.in/", "Home"),
             (title, "https://kavera-analytics.in/alerts", snippet))
    checks.footprint(ctx)
    return checks.domain_consistency(ctx)[0]


@pytest.mark.parametrize("snippet", [
    "Fake offers are sent from hr@kavera-hiring.in",
    "Beware of hr@kavera-hiring.in.",
    "Beware fake recruiters. They write from hr@kavera-hiring.in.",
    "Fraudsters say that all official emails come only from hr@kavera-hiring.in.",
    "Official-looking fake emails are sent from hr@kavera-hiring.in.",
    "Unofficial emails are sent from hr@kavera-hiring.in. Beware.",
    "Offers from hr@kavera-hiring.in are not genuine. Beware.",
    "Beware. Genuine offers never come from hr@kavera-hiring.in.",
    "Beware. Genuine offers come only from @kavera-analytics.in, not from hr@kavera-hiring.in.",
    "Beware. Genuine offers come from @kavera-analytics.in and fake ones from @kavera-hiring.in.",
    "Beware. Genuine offers come from @kavera-analytics.in. Others come from @kavera-hiring.in.",
    "Beware. Is hr@kavera-hiring.in official? No.",
    'Fake mail: "All official emails are sent only from hr@kavera-hiring.in."',
    "Fake mail: All official emails are sent only from hr@kavera-hiring.in.",
    "Beware. Do not believe that ... official emails are sent only from hr@kavera-hiring.in.",
    "Beware. Official emails are sent from hr@kavera-hiring.in ... are fake.",
    "Scammers use fake IDs, e.g. Official emails from hr@kavera-hiring.in.",
    "Do not trust Kavera Pvt. Ltd. Official emails from hr@kavera-hiring.in.",
    "Report fake offers from hr@kavera-hiring.in to help@kavera-analytics.in.",
    "Report fraud by hr@kavera-hiring.in.",
    "The fake mail asks you to write to hr@kavera-hiring.in.",
    "official emails are sent from hr@kavera-hiring.in. Beware of fake offers.",
    "Beware of a job scam. Emails with the company official letter are sent from hr@kavera-hiring.in.",
    "Beware of a job scam. The offers are sent only by email from hr@kavera-hiring.in.",
    "Beware of a job scam. Our company offers are sent from hr@kavera-hiring.in.",
    "Beware of a job scam. Please report to hr@kavera-hiring.in.",
    "Beware. Genuine offers come only from @kavera-analytics.in. Mr. Rao wrote from @kavera-hiring.in.",
])
def test_domain_named_on_a_fraud_page_is_not_trusted(snippet):
    found = recruiter_domain_after_reading(snippet)
    assert (found.severity, found.title) == (Severity.CRITICAL, "Domain imitates the company")


def test_company_name_in_the_offer_cannot_hide_a_warning():
    ctx = context(Offer("", company="Kavera not", emails=["hr@kavera-hiring.in"]))
    searches(ctx, ("Kavera fraud alert", "https://kavera.in/alerts",
                   "Beware. Genuine Kavera offers are not sent from hr@kavera-hiring.in."))
    checks.footprint(ctx)
    assert ctx.official_domain == "kavera.in"
    assert checks.domain_consistency(ctx)[0].severity == Severity.CRITICAL


@pytest.mark.parametrize("snippet", [
    "Beware of fake offers. Genuine offers come only from @kavera-hiring.in.",
    "Beware! Our official emails are always sent from hr@kavera-hiring.in",
    "Beware of fraud. Only emails from @kavera-hiring.in are genuine. We never ask for money.",
    ("All official Kavera Analytics emails come from @kavera-analytics.in or @kavera-hiring.in. "
     "Fake offers are sent from hr@kavera-jobs.in."),
    "Beware of scams. Please report fake offers to help@kavera-hiring.in.",
])
def test_domain_the_company_calls_genuine_is_trusted(snippet):
    found = recruiter_domain_after_reading(snippet)
    assert (found.severity, found.title) == (Severity.POSITIVE, "Recruiter uses the official domain")


def test_maps_jobs_and_probe():
    ctx = context()
    checks.footprint(ctx)
    assert checks.office_maps(ctx)[0].severity == Severity.POSITIVE
    ctx.offer.pay = [Money("₹120,000", 120000, "month")]
    listings = checks.job_listing(ctx)
    assert [f.severity for f in listings] == [Severity.POSITIVE, Severity.HIGH]
    assert listings[0].sources[0].url == "https://kavera-analytics.in/apply"
    assert checks.domain_probe(ctx, "kavera-analytics-careers.in")[0].severity == Severity.HIGH


@pytest.mark.parametrize("text, monthly", [
    ("₹25K-₹30K a month", 30000),
    ("₹300,000 a year", 25000),
    ("₹6 LPA", 50000),
    ("₹3L-₹6L a year", 50000),
    ("₹900 a day", 23400),
    ("₹5,000 a week", 21650),
    ("₹200 an hour", 41600),
    ("₹3L-₹6L", 50000),
    ("Competitive", None),
])
def test_listing_salary_is_read_per_month(text, monthly):
    assert checks._salary_max(text) == (None if monthly is None else pytest.approx(monthly))


def test_planner_replan_and_citations():
    offer = Offer("Company: Kavera Analytics Pvt Ltd", company=COMPANY, role="Analyst",
                  city="Pune", emails=["hr@kavera-analytics-careers.in"])
    agent = Agent(gateway())
    events = []
    report = agent.run(offer, on_event=events.append)
    assert any(s["name"] == "domain_probe" and s["added_by"] == "replan"
               for s in agent.last_investigation.steps)
    assert report.verdict == "likely_scam"
    assert all(src.url in agent.gateway.seen_urls for f in report.findings for src in f.sources)
    assert {"extracted", "search", "finding", "step", "report"} <= {e["type"] for e in events}


def test_planner_budget_skips():
    class Client:
        def search(self, params):
            return {"organic_results": []}

    from unittest.mock import patch

    import serpapi

    with patch.object(serpapi, "Client", lambda api_key: Client()):
        gw = SerpGateway(api_key="x", budget=1, cache_dir=None)
        agent = Agent(gw)
        agent.run(Offer("", company=COMPANY, role="Analyst"), budget=1)
    assert any(s["status"] == "skipped" and s["reason"] == "search budget used up"
               for s in agent.last_investigation.steps)


def test_failed_searches_are_stated_in_the_summary(monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    gw = SerpGateway(api_key=None, cache_dir=None)
    report = Agent(gw).run("Company: Kavera Analytics Pvt Ltd")
    assert "3 of 3 web searches could not run" in report.summary
    assert "could not run" not in Agent(gateway()).run(Offer("", company=COMPANY)).summary


GENUINE = f"Company: {COMPANY}\nRole: Analyst\nCity: Pune\nFrom: hr@kavera-analytics.in"
NOT_CHECKED = ("unverified", "Could not be checked (verify it yourself)")


def test_offer_is_not_called_genuine_when_no_search_ran(monkeypatch):
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_KEY", raising=False)
    no_key = Agent(SerpGateway(cache_dir=None)).run(GENUINE)
    no_budget = Agent(SerpGateway(api_key="x", cache_dir=None)).run(GENUINE, budget=0)
    no_company = Agent(gateway()).run("Hello, you are selected. Send your documents.")
    for report in (no_key, no_budget, no_company):
        assert (report.verdict, report.verdict_label) == NOT_CHECKED
        assert "does not mean it is safe" in report.summary
        assert "No strong warning signs" not in report.summary
    assert Agent(gateway()).run(GENUINE).verdict == "likely_genuine"


@pytest.mark.parametrize("step, verdict", [
    ("footprint", "unverified"),
    ("scam_reports", "unverified"),
    ("contact_trace", "unverified"),
    ("domain_probe", "unverified"),
    ("office_maps", "likely_genuine"),
    ("job_listing", "likely_genuine"),
    ("news", "likely_genuine"),
])
def test_which_failed_checks_stop_an_offer_being_called_genuine(monkeypatch, step, verdict):
    names = ["footprint", "scam_reports", "contact_trace", "domain_probe", "office_maps",
             "job_listing", "news"]
    for name in names:
        monkeypatch.setattr(checks, name, lambda *args: [])

    def fail(*args):
        raise OSError("network down")

    monkeypatch.setattr(checks, step, fail)
    offer = extract(GENUINE + "\nCall 91234 56789\nLink: kavera-jobs.xyz")
    assert Agent(gateway()).run(offer).verdict == verdict


def test_warnings_still_count_when_searches_could_not_run():
    offer = extract(GENUINE + "\nPay a registration fee of ₹2,000")
    assert Agent(SerpGateway(api_key="x", cache_dir=None)).run(offer, budget=0).verdict == "likely_scam"


def test_llm_summary_cannot_hide_that_the_offer_was_not_checked():
    class LLM:
        def summarize(self, report):
            return "This offer looks fine."

    report = Agent(SerpGateway(api_key="x", cache_dir=None)).run(GENUINE, budget=0, llm=LLM())
    assert "could not check" in report.summary


def test_scoring_and_llm_filter():
    high = Finding("x", Severity.HIGH, "High", "Test")
    critical = Finding("x", Severity.CRITICAL, "Critical", "Test")
    assert scoring.score([]) == 20
    assert scoring.verdict(20, []) == ("likely_genuine", "Looks genuine (verify anyway)")
    assert scoring.verdict(42, [high])[0] == "caution"
    assert scoring.verdict(65, [critical])[0] == "likely_scam"

    class LLM:
        def investigate(self, ctx):
            return [Finding("llm", Severity.CRITICAL, "Known", "Test", [Source(
                "Page", "https://kavera-analytics.in/careers")]),
                Finding("llm", Severity.HIGH, "Invented", "Test", [Source(
                    "Page", "https://invented.example/link")])]

        def summarize(self, report):
            return "Reviewed evidence."

    agent = Agent(gateway())
    report = agent.run(Offer("", company=COMPANY), llm=LLM())
    llm_findings = [f for f in report.findings if f.origin == "llm"]
    assert len(llm_findings) == 1
    assert llm_findings[0].severity == Severity.HIGH
    assert report.summary == "Reviewed evidence."


def test_tool_dispatch_and_nested_urls(tmp_path):
    class Client:
        def search(self, params):
            return {"jobs_results": [{"apply_options": [
                {"link": "https://apply.example.org/job"}],
                "source": {"link": "https://source.example.org/job"}}]}

    gw = SerpGateway(api_key="test", cache_dir=tmp_path)
    from unittest.mock import patch

    import serpapi

    with patch.object(serpapi, "Client", lambda api_key: Client()):
        tools = build_tools(gw)
        result = tools.call_tool("jobs_search", {"query": "fictional job"})
    assert "https://apply.example.org/job" in result
    assert "https://source.example.org/job" in gw.seen_urls
    assert {schema["function"]["name"] for schema in tools.openai_tool_schemas()} == {
        "web_search", "news_search", "maps_search", "jobs_search"}
    with pytest.raises(ValueError):
        tools.call_tool("unknown", {"query": "x"})
