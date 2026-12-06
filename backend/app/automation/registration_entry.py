"""Resolve the registration entry URL for legacy/manual portals."""

from urllib.parse import parse_qs, urlsplit

from app.automation.trust_domains import derive_trust_domains


def stable_submission_url(submission_url: str | None) -> str | None:
    if not submission_url:
        return None
    try:
        parsed = urlsplit(submission_url)
        target = parse_qs(parsed.query).get("target_redirect_uri", [None])[0]
    except ValueError:
        return None
    if target and target.startswith("https://"):
        return target
    return None


def resolve_entry_url(portal, journal) -> tuple[str, str, tuple[str, ...]]:
    url = portal.final_url
    stable = stable_submission_url(
        journal.submission_url if journal is not None else None
    )
    if stable:
        url = stable
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    trust = set(
        derive_trust_domains(
            url, journal.submission_url if journal is not None else ""
        )
    )
    trust.update(
        str(domain).lower().rstrip(".")
        for domain in (getattr(portal, "trust_domain_set", None) or ())
    )
    return url, host, tuple(sorted(trust))
