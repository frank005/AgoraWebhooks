"""Agora Webhooks Server: app setup, middleware and the dashboard page.
Routes live in the routes/ package."""
import base64
import json
import logging
import os
import secrets
from logging.handlers import RotatingFileHandler

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from config import Config
from database import create_tables
from mappings import PLATFORM_MAPPING, CLIENT_TYPE_MAPPING, PRODUCT_ID_MAPPING
from security import SecurityConfig
from timeutil import utcnow

# Logging: rotating file (LOG_MAX_MB x LOG_BACKUP_COUNT, default 20MB x 5 = ~100MB).
# Under systemd stdout already goes to the journal, so no console handler there.
_handlers = [RotatingFileHandler(Config.LOG_FILE, maxBytes=Config.LOG_MAX_MB * 1024 * 1024,
                                 backupCount=Config.LOG_BACKUP_COUNT)]
if not os.getenv("INVOCATION_ID"):  # set by systemd
    _handlers.append(logging.StreamHandler())
logging.basicConfig(
    level=getattr(logging, Config.LOG_LEVEL),
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=_handlers
)
logger = logging.getLogger(__name__)


class UTF8JSONResponse(JSONResponse):
    """JSON responses with an explicit UTF-8 charset (channel names may contain emoji)."""
    media_type = "application/json; charset=utf-8"

    def render(self, content) -> bytes:
        return json.dumps(content, ensure_ascii=False, allow_nan=False, indent=None,
                          separators=(",", ":"), default=str).encode("utf-8")


app = FastAPI(title="Agora Webhooks Server", version="1.0.0", default_response_class=UTF8JSONResponse)

# Add CORS middleware
# Open by default (public demo); set CORS_ORIGINS in .env to restrict.
if Config.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=Config.CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )


# Security headers middleware
@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    
    # Add security headers from config
    for header, value in SecurityConfig.SECURITY_HEADERS.items():
        response.headers[header] = value
    
    return response

# Optional HTTP Basic auth for the dashboard and API (off unless configured).
# The webhook endpoint and /health always stay open.
_AUTH_ENABLED = bool(Config.DASHBOARD_USERNAME and Config.DASHBOARD_PASSWORD)
if not _AUTH_ENABLED:
    logger.info("Dashboard login disabled (DASHBOARD_USERNAME/DASHBOARD_PASSWORD not set): dashboard and API are public")


def _is_public_path(request: Request) -> bool:
    path = request.url.path
    if path in ("/health", "/favicon.ico") or path.startswith("/.well-known/"):
        return True
    parts = path.strip("/").split("/")
    return request.method == "POST" and len(parts) == 2 and parts[1] == "webhooks"


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if not _AUTH_ENABLED or request.method == "OPTIONS" or _is_public_path(request):
        return await call_next(request)
    header = request.headers.get("authorization", "")
    if header.startswith("Basic "):
        try:
            username, _, password = base64.b64decode(header[6:]).decode("utf-8").partition(":")
        except Exception:
            username, password = "", ""
        if secrets.compare_digest(username.encode(), Config.DASHBOARD_USERNAME.encode()) and \
                secrets.compare_digest(password.encode(), Config.DASHBOARD_PASSWORD.encode()):
            return await call_next(request)
    return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="Agora Webhooks"'})


# Initialize database on startup
create_tables()
logger.info("Database tables created/verified")

# Templates and static assets for the web interface
templates = Jinja2Templates(directory="templates")
app.mount("/static", StaticFiles(directory="static"), name="static")

# Cache-busting version for /static assets: changes whenever a file changes
ASSET_VERSION = str(int(max(
    os.path.getmtime(os.path.join(root, f)) for root, _, files in os.walk("static") for f in files
)))

# Name lookups shared with the dashboard JS (mappings.py is the single source of truth)
DASHBOARD_MAPPINGS = {
    "platforms": {str(k): v for k, v in PLATFORM_MAPPING.items()},
    "client_types": {str(k): v for k, v in CLIENT_TYPE_MAPPING.items()},
    "products": {str(k): v for k, v in PRODUCT_ID_MAPPING.items()},
}


# API routes (imported after logging and the database are set up)
from routes import analytics, channels, export, users, webhooks  # noqa: E402

for _router in (webhooks.router, channels.router, users.router, export.router, analytics.router):
    app.include_router(_router)


@app.get("/", response_class=HTMLResponse)
async def web_interface(request: Request):
    """Main web interface for querying data"""
    return templates.TemplateResponse(request, "index.html", {
        "mappings": DASHBOARD_MAPPINGS,
        "asset_version": ASSET_VERSION,
    })


@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "timestamp": utcnow().isoformat()}


if __name__ == "__main__":
    # TLS is terminated by nginx; the app listens on plain HTTP behind it.
    logger.info(f"Starting server on {Config.HOST}:{Config.PORT}")
    # Pass the app object (not "main:app") so the module isn't imported twice.
    uvicorn.run(app, host=Config.HOST, port=Config.PORT, proxy_headers=True, forwarded_allow_ips="127.0.0.1")
