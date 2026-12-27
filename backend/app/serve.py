"""The one way to start the API: `python -m app.serve` (add --reload while developing).

Uvicorn would otherwise rewrite the caller's address from X-Forwarded-For, which lets anyone reset
the rate limits. The app decides for itself, using TRUSTED_PROXY_HOPS.
"""

import os
import sys

import uvicorn


def main() -> None:
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        reload="--reload" in sys.argv,
        proxy_headers=False,
        server_header=False,
    )


if __name__ == "__main__":
    main()
