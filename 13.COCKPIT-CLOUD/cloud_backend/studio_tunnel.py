"""The Studio is not served from this address.

api.archhub.io once carried an account's Studio from one of its PCs (/studio, /assets, /api and the
/v1/studio-tunnel claim and answer calls). No released desktop answers it, and this origin holds the account and
Cockpit sessions, so it serves only its own pages: every one of those addresses now says "not available" and nothing
a PC sends is stored or shown.

A browser that opened the Studio here may still hold a service worker from it. A worker's update check carries
`Service-Worker: script`, so any of these addresses answers that check with a worker that clears its caches and
unregisters itself.
"""
from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response

router = APIRouter(tags=["studio-tunnel"])

TEXT = "ArchHub is not available at this address. Open ArchHub on your PC."
# Empties what the Studio left in this browser for this origin: cached files, page storage, service workers.
FORGET = {"Clear-Site-Data": '"cache", "storage"'}
RETIRE_WORKER = """self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil((async () => {
  for (const key of await caches.keys()) await caches.delete(key);
  await self.registration.unregister();
  for (const page of await self.clients.matchAll({type: 'window'})) page.navigate(page.url).catch(() => {});
})()));
"""
_PAGE = ("<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,"
         "initial-scale=1'><title>ArchHub</title><body style='margin:0;padding:32px 16px;background:#0e0e11;"
         "color:#ece8e0;font:15px/1.5 Inter,system-ui,sans-serif'><h1 style='font-size:20px'>ArchHub</h1><p>"
         + TEXT + "</p></body></html>")


def not_available(request: Request) -> Response:
    path = request.url.path
    if path == "/studio/sw.js" or request.headers.get("service-worker", "").lower() == "script":
        return Response(RETIRE_WORKER, media_type="text/javascript", headers={"Cache-Control": "no-store"})
    headers = {"Cache-Control": "no-store", **FORGET}
    if request.method == "GET" and "text/html" in request.headers.get("accept", ""):
        return HTMLResponse(_PAGE, status_code=410, headers=headers)
    return JSONResponse({"ok": False, "error": "not available"}, status_code=410, headers=headers)


for _path in ("/studio", "/studio/{rest:path}", "/assets/{rest:path}", "/favicon.svg", "/m"):
    router.add_api_route(_path, not_available, methods=["GET"], include_in_schema=False)
router.add_api_route("/api/{rest:path}", not_available, methods=["GET", "POST"], include_in_schema=False)
# An older desktop that still asks for work waits its normal offline interval and asks again; it is not signed out.
router.add_api_route("/v1/studio-tunnel/{rest:path}", not_available, methods=["GET", "POST"], include_in_schema=False)