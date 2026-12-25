import hmac
import os

from fastapi import Request
from fastapi.responses import JSONResponse

LOCAL_HOSTS = {"127.0.0.1", "::1"}
PUBLIC_PATHS = {"/", "/docs", "/openapi.json"}


async def require_api_key(request: Request, call_next):
    """Protect every memory route with one shared key.

    Without RECALL_API_KEY only this computer may use the API. A deployed
    server with no key would show everyone's memories to anyone with the URL.
    """
    path = request.url.path
    if path in PUBLIC_PATHS or path == "/ui" or path.startswith("/ui/"):
        return await call_next(request)

    expected = os.getenv("RECALL_API_KEY", "").strip()
    if expected:
        given = request.headers.get("x-recall-key", "")
        if hmac.compare_digest(given.encode(), expected.encode()):
            return await call_next(request)
        return JSONResponse({"detail": "Wrong or missing Recall key."}, 401)

    # Requests forwarded by a proxy or tunnel are not local, even when the
    # proxy itself runs on this machine.
    local = (
        request.client is not None
        and request.client.host in LOCAL_HOSTS
        and "x-forwarded-for" not in request.headers
    )
    if local:
        return await call_next(request)
    return JSONResponse(
        {"detail": "Set RECALL_API_KEY on the server to use Recall remotely."}, 403
    )
