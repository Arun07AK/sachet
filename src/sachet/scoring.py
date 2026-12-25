"""Risk scoring and plain-language recommendations."""

from __future__ import annotations

from .models import WEIGHTS, Severity

# Until these have run, "no warning signs" only means that nobody looked.
ESSENTIAL_CHECKS = {
    "footprint": "the company search", "scam_reports": "the search for complaints",
    "contact_trace": "the search for the recruiter's contact details",
    "domain_probe": "the search for the recruiter's domain",
}


def score(findings):
    return max(0, min(100, 20 + sum(WEIGHTS[f.severity] for f in findings)))


def verdict(value, findings, unchecked=()):
    if any(f.severity == Severity.CRITICAL for f in findings):
        value = max(value, 70)
    if value >= 60:
        return "likely_scam", "Likely scam"
    if value >= 30:
        return "caution", "Proceed with caution"
    if unchecked:
        return "unverified", "Could not be checked (verify it yourself)"
    return "likely_genuine", "Looks genuine (verify anyway)"


def next_steps(report):
    steps = ["Do not pay any fee to get or keep a job."]
    if report.verdict == "unverified":
        steps.append("Check again with the company name in the text and web searches available, "
                     "or look the company up yourself.")
    if report.official_domain:
        steps += [f"Check the role on the official careers page at {report.official_domain}.",
                  f"Reply only to an address at {report.official_domain} after verification."]
    steps += [("If you lost money, call the National Cyber Crime Helpline 1930 or report at "
               "https://cybercrime.gov.in."), "Report fake job posts on the platform where they appear."]
    return steps


def summary_text(report):
    key = [f for f in report.findings if f.severity in {Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM}]
    failed = sum(not call.ok for call in report.calls)
    note = (f" {failed} of {len(report.calls)} web searches could not run, so this result is incomplete."
            if failed else "")
    if report.verdict == "unverified":
        names = [ESSENTIAL_CHECKS[name] for name in report.unchecked]
        why = (" and ".join(filter(None, [", ".join(names[:-1]), names[-1]])) + " did not run"
               if report.offer.company else "no company name was found in the text")
        concerns = " Concerns so far: " + "; ".join(f.title.lower() for f in key[:2]) + "." if key else ""
        return (f"Sachet could not check this offer, because {why}. That does not mean it is safe."
                f"{concerns} Verify the role with the company before sharing money or documents." + note)
    if key:
        return f"This offer has a {report.score}/100 risk score. Key concerns: " + "; ".join(
            f.title.lower() for f in key[:2]) + ". Verify independently before sharing money or documents." + note
    return (f"This offer has a {report.score}/100 risk score. No strong warning signs were found. "
            "Verify the role with the company before sharing documents." + note)
