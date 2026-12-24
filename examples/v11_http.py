"""Local-only, public, read-only HTTP demo. Requires optional Uvicorn server."""
from vanta.http_app import AuthMode, HttpApplication, Response, Route


async def status(_request):
    return Response.json({"status": "ok"})


app = HttpApplication(
    (Route("GET", "/status", status, AuthMode.PUBLIC),),
    allowed_hosts=("127.0.0.1:8000",),
    require_https=False,  # Explicit development-only exception; public loopback only.
)
