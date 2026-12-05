"""
Shared rate limiter.

Production traffic arrives through a Cloudflare Tunnel, so the socket peer is
always the tunnel and X-Forwarded-For can be supplied by the client. Cloudflare
sets CF-Connecting-IP itself at its edge and overwrites any client-supplied
value, which makes it the only header that identifies the real client.
"""

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def get_client_ip(request: Request) -> str:
    """Identify the client for rate limiting."""
    cloudflare_client_ip = request.headers.get("cf-connecting-ip")
    if cloudflare_client_ip:
        return cloudflare_client_ip
    # No Cloudflare header means a direct connection (local development).
    return get_remote_address(request)


limiter = Limiter(key_func=get_client_ip)
