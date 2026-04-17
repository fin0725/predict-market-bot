"""FastAPI server for the PolyBot dashboard. Read-only in Phase 1."""
import asyncio
import hashlib
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, Response, status
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from dashboard.data_loader import (
    get_kpis,
    get_open_positions,
    get_recent_activity,
    get_closed_trades,
    get_all_predictions,
    get_failure_summary,
)
from dashboard import sync

BASE_DIR = Path(__file__).parent
TEMPLATES = Jinja2Templates(directory=str(BASE_DIR / "templates"))

# Seconds between background git-pull attempts. Set to 0 to disable.
SYNC_INTERVAL = int(os.environ.get("POLYBOT_DASHBOARD_SYNC_INTERVAL", "60"))


@asynccontextmanager
async def _lifespan(app: FastAPI):
    task = None
    if SYNC_INTERVAL > 0:
        task = asyncio.create_task(sync.background_loop(SYNC_INTERVAL))
    try:
        yield
    finally:
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass


app = FastAPI(title="PolyBot Dashboard", lifespan=_lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")


def _strip_volatile(payload):
    """Remove fields that change every request (e.g. generated_at) before hashing."""
    if isinstance(payload, dict):
        return {k: _strip_volatile(v) for k, v in payload.items() if k != "generated_at"}
    if isinstance(payload, list):
        return [_strip_volatile(v) for v in payload]
    return payload


def _etag(payload) -> str:
    stable = _strip_volatile(payload)
    raw = json.dumps(stable, sort_keys=True, default=str).encode()
    return hashlib.sha256(raw).hexdigest()[:16]


def _maybe_304(request: Request, payload):
    etag = _etag(payload)
    inm = request.headers.get("if-none-match")
    if inm == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers={"ETag": etag})
    return JSONResponse(content=payload, headers={"ETag": etag})


@app.get("/", response_class=HTMLResponse)
def overview(request: Request):
    return TEMPLATES.TemplateResponse("overview.html", {
        "request": request,
        "kpis": get_kpis(),
        "activity": get_recent_activity(10),
    })


@app.get("/positions", response_class=HTMLResponse)
def positions(request: Request):
    return TEMPLATES.TemplateResponse("positions.html", {
        "request": request,
        "kpis": get_kpis(),
        "positions": get_open_positions(),
    })


@app.get("/history", response_class=HTMLResponse)
def history(request: Request):
    return TEMPLATES.TemplateResponse("history.html", {
        "request": request,
        "kpis": get_kpis(),
        "trades": get_closed_trades(),
    })


@app.get("/predictions", response_class=HTMLResponse)
def predictions(request: Request):
    return TEMPLATES.TemplateResponse("predictions.html", {
        "request": request,
        "kpis": get_kpis(),
        "predictions": get_all_predictions(),
    })


@app.get("/failures", response_class=HTMLResponse)
def failures(request: Request):
    return TEMPLATES.TemplateResponse("failures.html", {
        "request": request,
        "kpis": get_kpis(),
        "summary": get_failure_summary(),
    })


@app.get("/api/kpis")
def api_kpis(request: Request):
    return _maybe_304(request, get_kpis())


@app.get("/api/positions")
def api_positions(request: Request):
    return _maybe_304(request, get_open_positions())


@app.get("/api/activity")
def api_activity(request: Request):
    return _maybe_304(request, get_recent_activity(20))


from fastapi import HTTPException
from pydantic import BaseModel

from dashboard import controls


class ClosePositionBody(BaseModel):
    market_id: str
    reason: str = ""


@app.post("/api/control/stop")
def control_stop():
    controls.stop_bot()
    return {"ok": True}


@app.post("/api/control/resume")
def control_resume():
    controls.resume_bot()
    return {"ok": True}


@app.post("/api/control/force-scan")
def control_force_scan():
    if controls.is_scan_rate_limited():
        raise HTTPException(status_code=429, detail="Force scan rate-limited (10 min cooldown)")
    controls.request_force_scan()
    return {"ok": True}


@app.post("/api/control/close-position")
def control_close_position(body: ClosePositionBody):
    controls.enqueue_close_position(market_id=body.market_id, reason=body.reason)
    return {"ok": True}


@app.post("/api/control/sync")
def control_sync():
    """Manual trigger for `git pull --ff-only`. Returns last-sync state."""
    return sync.pull_once()


@app.get("/api/sync")
def api_sync():
    return sync.get_last_sync()
