"""Auth network security helpers: trusted-proxy IP parsing, E.164 & CSRF guards."""

from __future__ import annotations

import ipaddress
import re

from fastapi import Request

from app.core.config import Settings
from app.core.errors import DomainValidationError, ForbiddenError

INDIA_MOBILE_E164_RE = re.compile(r"^\+91[6-9][0-9]{9}$")


def validate_india_mobile_e164(phone_e164: str) -> str:
    """Validate and normalize canonical Indian mobile E.164 format (`+91[6-9][0-9]{9}`)."""
    cleaned = phone_e164.strip()
    if INDIA_MOBILE_E164_RE.match(cleaned) is None:
        raise DomainValidationError(
            "Phone number must be a valid Indian mobile number in +91XXXXXXXXXX format."
        )
    return cleaned


def _parse_ip(raw_ip: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(raw_ip.strip())
    except ValueError:
        return None


def extract_client_ip(request: Request, settings: Settings) -> str:
    """Extract client IP using trusted proxy CIDR & hop rules, ignoring spoofed headers.

    - Fail-closed when TRUSTED_PROXY_CIDRS is empty: uses socket peer IP and ignores
      X-Forwarded-For completely (even if TRUSTED_PROXY_COUNT > 0).
    - Validates that the direct socket peer belongs to TRUSTED_PROXY_CIDRS before
      inspecting X-Forwarded-For.
    - Strips contiguous right-most trusted proxy hops; when TRUSTED_PROXY_COUNT > 0,
      requires at least that many XFF hops and exact trusted-hop count match.
    """
    peer_host = request.client.host if request.client is not None else "127.0.0.1"
    peer_ip = _parse_ip(peer_host)
    safe_peer = str(peer_ip) if peer_ip is not None else "127.0.0.1"

    if not settings.trusted_proxy_cidrs:
        return safe_peer

    networks = [
        ipaddress.ip_network(cidr, strict=False) for cidr in settings.trusted_proxy_cidrs
    ]
    if peer_ip is None or not any(peer_ip in net for net in networks):
        return safe_peer

    xff_header = request.headers.get("X-Forwarded-For", "").strip()
    if not xff_header:
        return safe_peer

    raw_hops = [part.strip() for part in xff_header.split(",") if part.strip()]
    if settings.trusted_proxy_count > 0 and len(raw_hops) < settings.trusted_proxy_count:
        return safe_peer

    chain = [*raw_hops, safe_peer]
    trusted_hops_stripped = 0
    for candidate_raw in reversed(chain):
        parsed = _parse_ip(candidate_raw)
        if parsed is None:
            return safe_peer
        if any(parsed in net for net in networks):
            trusted_hops_stripped += 1
            continue
        if (
            settings.trusted_proxy_count > 0
            and trusted_hops_stripped != settings.trusted_proxy_count
        ):
            return safe_peer
        return str(parsed)
    return safe_peer


def validate_csrf_headers(request: Request, settings: Settings) -> None:
    """Enforce exact Origin and Sec-Fetch-Site validation unconditionally (including `test`)."""
    sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if sec_fetch_site == "cross-site":
        raise ForbiddenError("Cross-site cookie request rejected by CSRF guard.")

    origin = request.headers.get("Origin", "").strip().rstrip("/")
    if not origin:
        raise ForbiddenError("Origin header is required for cookie session mutation.")

    if origin not in settings.cors_origins:
        raise ForbiddenError("Origin header is not in allowed CORS origins.")
