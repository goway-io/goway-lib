"""Which internet address a request came from, for limits counted per address."""

import ipaddress


def caller_address(headers, peer: str | None) -> str:
    """The address our own proxy saw. It appends to X-Forwarded-For, so the last entry is the one a
    caller cannot forge; anything before it is whatever the caller chose to send. Behind goway-edge the header
    holds that one address."""
    forwarded = headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.rsplit(",", 1)[-1].strip()
    return peer or "unknown"


def counted_as(address: str) -> str:
    """An IPv6 caller is counted per /64, the block one subscriber normally holds."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    ip = getattr(ip, "ipv4_mapped", None) or ip
    if ip.version == 4:
        return str(ip)
    return str(ipaddress.ip_network(f"{ip}/64", strict=False))
