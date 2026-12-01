from urllib.parse import urlsplit

from publicsuffix2 import get_sld  # type: ignore[import-untyped]


def normalize_host(host: str) -> str:
    return (host or "").strip().lower().rstrip(".")


def registrable_domain(host: str) -> str:
    normalized = normalize_host(host)
    if not normalized:
        return ""
    return get_sld(normalized) or normalized


def derive_trust_domains(*urls: str) -> tuple[str, ...]:
    domains: set[str] = set()
    for url in urls:
        if not url:
            continue
        parsed = urlsplit(url)
        host = normalize_host(parsed.hostname or "")
        if not host:
            continue
        domains.add(host)
        registrable = registrable_domain(host)
        if registrable:
            domains.add(registrable)
    return tuple(sorted(domains))


def host_allowed(host: str, trust_domains: tuple[str, ...]) -> bool:
    normalized = normalize_host(host)
    if not normalized:
        return False
    allowed = {normalize_host(item) for item in trust_domains}
    return normalized in allowed or registrable_domain(normalized) in allowed
