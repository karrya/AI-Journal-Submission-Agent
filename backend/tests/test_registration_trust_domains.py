from app.automation.trust_domains import (
    derive_trust_domains,
    host_allowed,
    registrable_domain,
)


def test_registrable_domain_handles_multi_part_suffixes():
    assert registrable_domain("register.example.com") == "example.com"
    assert registrable_domain("register.example.co.uk") == "example.co.uk"
    assert registrable_domain("localhost") == "localhost"


def test_derive_trust_domains_keeps_hosts_and_registrable_domains():
    domains = derive_trust_domains(
        "https://register.example.com/start",
        "https://journal.example.co.uk/about",
    )
    assert domains == (
        "example.co.uk",
        "example.com",
        "journal.example.co.uk",
        "register.example.com",
    )


def test_host_allowed_rejects_lookalike_suffix():
    assert host_allowed("auth.example.com", ("example.com",)) is True
    assert host_allowed("example.com.evil.net", ("example.com",)) is False
