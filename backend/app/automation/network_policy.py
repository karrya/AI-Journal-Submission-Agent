"""Network boundaries for interactive submission automation."""

from __future__ import annotations

import ipaddress
import os
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit


class BrowserSecurityError(ValueError):
    """A browser operation crossed its explicit security boundary."""


@dataclass(frozen=True)
class ResolvedBrowserUrl:
    url: str
    host: str
    port: int
    ip_addresses: tuple[str, ...]
    scheme: str


def _default_resolver(host: str, port: int) -> list[tuple[int, str]]:
    return [
        (int(item[0]), str(item[4][0]))
        for item in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    ]


class BrowserNetworkPolicy:
    """Allow only named hosts and globally routable production addresses."""

    def __init__(
        self,
        *,
        allowed_hosts: tuple[str, ...],
        allow_loopback: bool = False,
        environment: str | None = None,
        resolver=None,
    ):
        self.environment = environment or os.environ.get("ENVIRONMENT", "production")
        if allow_loopback and self.environment != "test":
            raise BrowserSecurityError(
                "loopback access is only allowed in the test environment"
            )
        self.allow_loopback = allow_loopback
        self.allowed_hosts = tuple(
            dict.fromkeys(self._normalize_host(host) for host in allowed_hosts)
        )
        if not self.allowed_hosts or any(not host for host in self.allowed_hosts):
            raise BrowserSecurityError("at least one browser host must be approved")
        self._resolver = resolver or _default_resolver

    @staticmethod
    def _normalize_host(host: str) -> str:
        try:
            normalized = host.lower().rstrip(".")
            if not normalized or any(character in normalized for character in "/@:%"):
                if ":" not in normalized:
                    raise ValueError
            return normalized.encode("idna").decode("ascii")
        except (AttributeError, UnicodeError, ValueError) as exc:
            raise BrowserSecurityError("invalid approved browser host") from exc

    def _is_allowed_loopback(self, host: str) -> bool:
        if not self.allow_loopback:
            return False
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False

    def validate(self, url: str) -> ResolvedBrowserUrl:
        try:
            parsed = urlsplit(url)
            port = parsed.port
            host = self._normalize_host(parsed.hostname or "")
        except ValueError as exc:
            if isinstance(exc, BrowserSecurityError):
                raise
            raise BrowserSecurityError("invalid browser URL") from exc
        if parsed.username is not None or parsed.password is not None:
            raise BrowserSecurityError("browser URLs must not contain credentials")
        if host not in self.allowed_hosts:
            raise BrowserSecurityError(
                f"browser host is not approved: {host or 'unknown'}"
            )

        loopback = self._is_allowed_loopback(host)
        if parsed.scheme == "https":
            scheme = "https"
            effective_port = port or 443
        elif loopback and parsed.scheme == "http":
            scheme = "http"
            effective_port = port or 80
        else:
            raise BrowserSecurityError(
                "HTTPS is required outside the loopback test exception"
            )
        if not loopback and effective_port != 443:
            raise BrowserSecurityError(
                "public browser navigation must use HTTPS port 443"
            )

        try:
            answers = self._resolver(host, effective_port)
        except (OSError, socket.gaierror) as exc:
            raise BrowserSecurityError(
                "approved browser host could not be resolved"
            ) from exc
        addresses = tuple(dict.fromkeys(str(address) for _family, address in answers))
        if not addresses:
            raise BrowserSecurityError("approved browser host has no resolved address")
        for address in addresses:
            try:
                ip = ipaddress.ip_address(address)
            except ValueError as exc:
                raise BrowserSecurityError(
                    "approved browser host returned an invalid address"
                ) from exc
            if loopback:
                if not ip.is_loopback:
                    raise BrowserSecurityError(
                        "loopback test host resolved to a non-loopback address"
                    )
            elif not ip.is_global:
                raise BrowserSecurityError(
                    "browser host resolved to a forbidden address range"
                )
        return ResolvedBrowserUrl(url, host, effective_port, addresses, scheme)

    def chromium_resolver_rules(self) -> str:
        """Pin approved names while Chromium performs the actual connection."""
        rules = []
        for host in self.allowed_hosts:
            scheme = "http" if self._is_allowed_loopback(host) else "https"
            resolved = self.validate(f"{scheme}://{self._url_host(host)}/")
            rules.append(f"MAP {host} {resolved.ip_addresses[0]}")
        rules.append("MAP * ~NOTFOUND")
        return ",".join(rules)

    @staticmethod
    def _url_host(host: str) -> str:
        return f"[{host}]" if ":" in host else host
