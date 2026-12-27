from fastapi import Request


def client_ip(request: Request) -> str:
    """The caller's address. Only the entry added by our own proxies is trusted."""
    hops = request.app.state.settings.trusted_proxy_hops
    if hops > 0:
        parts = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(parts) >= hops:
            return parts[-hops][:64]
    return request.client.host if request.client else "unknown"
