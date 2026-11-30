"""Public release metadata and authenticated, permission-scoped portal reports."""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from fastapi.encoders import jsonable_encoder
from pydantic import ValidationError
from app.api.v1.endpoints.mcp_access import authorized_viewer, allowed_tools
from app.db.session import get_db
from app.services.mcp_diagnostics import TOOLS
from app.core.config import get_settings
from app.services.update_service import active_release

router = APIRouter()
VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
TOOL = {
    "name": "get_portal_version",
    "description": "دریافت نسخه و شناسه کامیت فعال پرتال فایپکو",
    "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False},
}


def error(code, message, request_id=None, status=200):
    return JSONResponse({"jsonrpc": "2.0", "id": request_id,
                         "error": {"code": code, "message": message}}, status_code=status)


@router.post("")
async def portal_mcp(request: Request):
    settings = get_settings()
    if not settings.MCP_VERSION_ENABLED:
        return Response(status_code=404)
    return await handle_rpc(request)


@router.post("/diagnostics")
async def diagnostic_mcp(request: Request, db=Depends(get_db)):
    viewer = await authorized_viewer(request, db)
    return await handle_rpc(request, db, viewer)


async def handle_rpc(request, db=None, viewer=None):
    settings = get_settings()
    origin = request.headers.get("origin")
    if origin is not None and origin != settings.FRONTEND_URL.rstrip("/"):
        return Response(status_code=403)
    if request.headers.get("content-type", "").partition(";")[0].lower() != "application/json":
        return Response(status_code=415)
    header_version = request.headers.get("mcp-protocol-version")
    if header_version is not None and header_version not in VERSIONS:
        return error(-32600, "Unsupported MCP protocol version", status=400)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > 32768:
            return Response(status_code=413)
        body.extend(chunk)
    try:
        msg = json.loads(body)
    except (ValueError, RecursionError):
        return error(-32700, "Invalid JSON", status=400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
        return error(-32600, "Invalid request", status=400)
    method = msg["method"]
    if "id" not in msg:
        return Response(status_code=202)
    rid = msg["id"]
    if type(rid) not in (int, str):
        return error(-32600, "Invalid request id", status=400)
    params = msg.get("params", {})
    if not isinstance(params, dict):
        return error(-32602, "Invalid parameters", rid)
    names = await allowed_tools(db, viewer) if viewer is not None else set()
    if viewer is not None and not names:
        raise HTTPException(403)
    if method == "initialize":
        version = params.get("protocolVersion")
        if not isinstance(version, str):
            return error(-32602, "Missing protocolVersion", rid)
        result = {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "faipco-portal", "version": "1.0"}}
        if viewer is not None:
            result["instructions"] = (
                "به پرسش مدیر با داده‌های ابزارهای مجاز پاسخ بده. برای گزارش کلی، ابزارهای مرتبط را بخوان. "
                "بازه، زمان نمونه و محدوده سایت را ذکر کن. در تشخیص خطا، مشاهده را از علت احتمالی جدا کن. "
                "برای بررسی باگ از شناسه یا کد پیگیری شروع کن. اگر ابزار تخصصی هست ابتدا آن را بخوان. "
                "با evidence_catalog فیلدها و رابطه‌ها را پیدا کن و با evidence_query رکورد مرتبط و تاریخچه را بررسی کن. "
                "برای خطای سرور محل کد را از error_stack_frames بخوان. برای رتبه وام از loan_payment_queue استفاده کن. "
                "شناسه‌ها، ترتیب زمانی، شواهد ناقص و قدم بعدی برای تأیید علت را گزارش کن. "
                "پذیرش سرویس، رسید گوشی و کلیک را جدا گزارش کن. نبود نمونه یا مجوز را صفر حساب نکن."
            )
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        tools = [TOOL] + [
            {"name": name, "description": description, "inputSchema": model.model_json_schema(),
             "annotations": TOOL["annotations"]} for name, (model, _, description) in TOOLS.items() if name in names]
        result = {"tools": tools}
    elif method == "tools/call" and viewer is not None and params.get("name") != TOOL["name"]:
        name = params.get("name")
        if not isinstance(name, str) or name not in names:
            return error(-32602, "Unknown tool", rid)
        model, run, _ = TOOLS[name]
        try:
            args = model.model_validate(params.get("arguments", {}))
        except ValidationError:
            return error(-32602, "Invalid parameters", rid)
        try:
            data = jsonable_encoder(await run(db, viewer, args))
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
            data = {"found": False}
        result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]}
    elif method == "tools/call":
        if params.get("name") != TOOL["name"] or params.get("arguments", {}) != {}:
            return error(-32602, "Unknown tool or invalid arguments", rid)
        version, commit = await asyncio.to_thread(active_release)
        release = {"version": version, "commit": commit or None}
        result = {"structuredContent": release,
                  "content": [{"type": "text", "text": json.dumps(release, ensure_ascii=False)}]}
    else:
        return error(-32601, "Method not found", rid)
    return JSONResponse({"jsonrpc": "2.0", "id": rid, "result": result})
