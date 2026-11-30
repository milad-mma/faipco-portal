"""Single registered OAuth client for read-only diagnostics. Codes and tokens are opaque."""
import base64
import hashlib
import re
import secrets
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.mcp_grant import McpDiagnosticGrant as Grant
from app.models.user import User
from app.models.user_session import UserSession
from app.repositories.user_repository import UserRepository

router = APIRouter()
SCOPE = "portal.reports.read"
CLIENT = "faipco-diagnostics"
PATH = "/api/v1/mcp/diagnostics"


def config():
    s = get_settings()
    if (not s.MCP_DIAGNOSTICS_ENABLED or len(s.MCP_DIAGNOSTICS_CLIENT_SECRET) < 32
            or not s.FRONTEND_URL.startswith("https://") or not s.MCP_DIAGNOSTICS_REDIRECT_URI.startswith("https://")
            or urlsplit(s.MCP_DIAGNOSTICS_REDIRECT_URI).fragment):
        raise HTTPException(404)
    return s


def resource():
    return config().FRONTEND_URL.rstrip("/") + PATH


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def binding():
    s = config()
    return digest("|".join((resource(), CLIENT, SCOPE, "evidence-v1", s.MCP_DIAGNOSTICS_REDIRECT_URI, s.MCP_DIAGNOSTICS_CLIENT_SECRET)))


async def allowed_tools(db, user):
    from app.services.mcp_diagnostics import TOOLS
    if user.is_superuser:
        return set(TOOLS)
    repo = UserRepository(db)
    global_codes = await repo.get_permission_codes(user.id)
    module_codes = await repo.get_all_permission_codes(user.id)
    names = set()
    if "system.logs" in global_codes:
        names.update(("error_summary", "error_group_detail", "notification_summary", "notification_event_detail"))
    if "system.backup" in global_codes:
        names.add("server_resources")
    if module_codes.intersection({"loans.view", "loans.finance", "advances.view", "advances.finance"}):
        names.add("management_summary")
    return names


@router.get("/resource-metadata")
async def protected_metadata():
    return {"resource": resource(), "authorization_servers": [config().FRONTEND_URL.rstrip("/")],
            "scopes_supported": [SCOPE], "bearer_methods_supported": ["header"]}


@router.get("/authorization-metadata")
async def authorization_metadata():
    base = config().FRONTEND_URL.rstrip("/")
    return {"issuer": base, "authorization_endpoint": base + "/mcp-consent",
            "token_endpoint": base + "/api/v1/mcp/oauth/token", "scopes_supported": [SCOPE],
            "response_types_supported": ["code"], "grant_types_supported": ["authorization_code"],
            "code_challenge_methods_supported": ["S256"], "token_endpoint_auth_methods_supported": ["client_secret_post", "client_secret_basic"]}


class Consent(BaseModel):
    client_id: str
    redirect_uri: str
    response_type: str
    code_challenge: str
    code_challenge_method: str
    state: str
    scope: str = SCOPE
    resource: str | None = None


@router.post("/approve")
async def approve(data: Consent, request: Request, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    s = config()
    if (data.client_id != CLIENT or data.redirect_uri != s.MCP_DIAGNOSTICS_REDIRECT_URI or
        data.response_type != "code" or data.code_challenge_method != "S256" or data.scope != SCOPE or
        data.resource not in (None, resource()) or not re.fullmatch("[A-Za-z0-9_-]{43}", data.code_challenge)
        or not 1 <= len(data.state) <= 2048):
        raise HTTPException(400, "درخواست اتصال نامعتبر است.")
    if not await allowed_tools(db, user):
        raise HTTPException(403, "دسترسی به گزارش‌های پرتال لازم است.")
    if not request.state.session_sid:
        raise HTTPException(403, "ورود دوباره به پرتال لازم است.")
    now = datetime.now(timezone.utc)
    await db.execute(delete(Grant).where(Grant.expires_at <= now))
    code = secrets.token_urlsafe(32)
    db.add(Grant(digest=digest(code), user_id=user.id, sid=request.state.session_sid,
                 binding=binding(), challenge=data.code_challenge, expires_at=now + timedelta(minutes=3)))
    await db.commit()
    separator = "&" if "?" in data.redirect_uri else "?"
    return {"redirect": data.redirect_uri + separator + urlencode({"code": code, "state": data.state})}


def oauth_error(name, status=400):
    return JSONResponse({"error": name}, status_code=status, headers={"Cache-Control": "no-store"})


@router.post("/token")
async def exchange(request: Request, db: AsyncSession = Depends(get_db)):
    s = config()
    form = await request.form()
    client, secret = form.get("client_id", ""), form.get("client_secret", "")
    authorization = request.headers.get("authorization", "")
    if authorization.startswith("Basic "):
        try:
            client, secret = base64.b64decode(authorization[6:], validate=True).decode().split(":", 1)
        except (ValueError, UnicodeError):
            return oauth_error("invalid_client", 401)
    if client != CLIENT or not isinstance(secret, str) or not secrets.compare_digest(secret.encode(), s.MCP_DIAGNOSTICS_CLIENT_SECRET.encode()):
        return oauth_error("invalid_client", 401)
    verifier, code = form.get("code_verifier", ""), form.get("code", "")
    if (form.get("grant_type") != "authorization_code" or form.get("redirect_uri") != s.MCP_DIAGNOSTICS_REDIRECT_URI
        or form.get("resource") not in (None, resource()) or not isinstance(verifier, str)
        or not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", verifier) or not isinstance(code, str)):
        return oauth_error("invalid_grant")
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    now = datetime.now(timezone.utc)
    grant = (await db.execute(delete(Grant).where(Grant.digest == digest(code), Grant.challenge == challenge,
        Grant.binding == binding(), Grant.expires_at > now).returning(Grant.user_id, Grant.sid))).one_or_none()
    if grant is None:
        return oauth_error("invalid_grant")
    token = secrets.token_urlsafe(48)
    db.add(Grant(digest=digest(token), user_id=grant.user_id, sid=grant.sid, challenge=None,
                 binding=binding(), expires_at=now + timedelta(hours=1)))
    await db.commit()
    return JSONResponse({"access_token": token, "token_type": "Bearer", "expires_in": 3600, "scope": SCOPE},
                        headers={"Cache-Control": "no-store", "Pragma": "no-cache"})


async def authorized_viewer(request, db):
    base = config().FRONTEND_URL.rstrip("/")
    denied = HTTPException(401, headers={"WWW-Authenticate": f'Bearer resource_metadata="{base}/api/v1/mcp/oauth/resource-metadata", scope="{SCOPE}"'})
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not re.fullmatch("[A-Za-z0-9_-]{64}", token):
        raise denied
    uid = await db.scalar(select(Grant.user_id).join(UserSession,
        (UserSession.sid == Grant.sid) & (UserSession.user_id == Grant.user_id)).where(
        Grant.digest == digest(token), Grant.binding == binding(), Grant.challenge.is_(None),
        Grant.expires_at > datetime.now(timezone.utc), UserSession.revoked_at.is_(None)))
    if uid is None:
        raise denied
    user, employee_active = await UserRepository(db).get_by_id_with_employee_status(uid)
    if not user or not user.is_active or user.must_change_password or employee_active is False:
        raise denied
    return user
