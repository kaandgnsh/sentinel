"""Browser session logout: clear cookies for the operator's private domains.

The goal of arming is that *private* sites (bank, email, …) appear logged out,
while everything else looks normal. We do that by deleting only the cookies
whose host matches a configured private domain, from each browser's cookie
database — operated while the browser is closed.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class BrowserProfile:
    browser: str  # "chromium" | "firefox"
    name: str
    cookie_db: Path


def host_matches(host: str, domain: str) -> bool:
    """True if a cookie ``host`` belongs to ``domain`` or a subdomain of it.

    ``bank.com`` matches ``bank.com``, ``.bank.com`` and ``mail.bank.com`` but
    not ``notbank.com`` or ``bank.com.evil.com``.
    """
    host = host.lower().lstrip(".")
    domain = domain.lower().lstrip(".")
    if not host or not domain:
        return False
    return host == domain or host.endswith("." + domain)
