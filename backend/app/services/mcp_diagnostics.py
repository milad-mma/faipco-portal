"""Bounded, read-only views for the diagnostic MCP endpoint."""
from datetime import datetime, timedelta, timezone
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from app.api.v1.endpoints import notification_tracking as tracking
from app.models.error_log import ErrorLog, ErrorLogOccurrence as Occ
from app.models.office_automation import OaNotificationOutbox as Office
from app.models.push_dispatch import PushDispatchDelivery as Delivery, PushDispatchJob as Job
from app.services.error_log_service import diagnose_rows
from app.services.push_dispatch import dispatch_origin


class Window(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    hours: int = Field(24, ge=1, le=168)


class ErrorGroup(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    group_id: int = Field(gt=0)


class Event(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    source: Literal["dispatch", "office"]
    event_id: int = Field(gt=0)
    offset: int = Field(0, ge=0, le=10000)


async def describe_groups(db, rows):
    diagnoses = await diagnose_rows(db, [row for row, _ in rows]) if rows else {}
    return [{"group_id": r.id, "kind": r.kind, "category": r.category, "occurrences_in_window": n,
             "lifetime_occurrences": r.count, "last_seen": r.last_seen, "resolved": r.resolved_at is not None,
             "diagnosis": {k: diagnoses[r.id][k] for k in ("key", "level", "title")}} for r, n in rows]


async def error_summary(db, viewer, args):
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=args.hours)
    def interval(begin, end):
        return (Occ.occurred_at >= begin, Occ.occurred_at < end)
    totals = await db.execute(select(func.count(Occ.id), func.count(func.distinct(Occ.error_id))).where(*interval(start, now)))
    count, groups = totals.one()
    previous = await db.scalar(select(func.count(Occ.id)).where(*interval(start - (now-start), start)))
    counts = select(Occ.error_id, func.count(Occ.id).label("n")).where(*interval(start, now)).group_by(Occ.error_id).subquery()
    rows = (await db.execute(select(ErrorLog, counts.c.n).join(counts, counts.c.error_id == ErrorLog.id)
                             .order_by(counts.c.n.desc(), ErrorLog.id).limit(15))).all()
    return {"from": start, "until": now, "stored_occurrences": count, "distinct_groups": groups,
            "previous_equal_window_occurrences": previous, "top_groups": await describe_groups(db, rows)}


async def error_detail(db, viewer, args):
    row = await db.get(ErrorLog, args.group_id)
    if row is None:
        return {"found": False}
    diagnosis = (await diagnose_rows(db, [row]))[row.id]
    events = await db.execute(select(Occ.occurred_at, Occ.request_id).where(Occ.error_id == row.id)
                              .order_by(Occ.occurred_at.desc()).limit(20))
    # Match against the application's registered route templates to exclude raw URL data.
    from app.main import app
    request = (row.last_request or "").partition(" ")
    path = request[2].partition("?")[0]
    route = next((r.path for r in app.routes if request[0] in (getattr(r, "methods", None) or ())
                  and r.path_regex.fullmatch(path)), None)
    import re
    exc = re.search(r"\b([A-Za-z_]{1,50}(?:Error|Exception))\b", row.message or "")
    return {"group_id": row.id, "kind": row.kind, "category": row.category, "route": route,
            "exception_class": exc.group(1) if exc else None, "first_seen": row.first_seen,
            "last_seen": row.last_seen, "lifetime_occurrences": row.count,
            "diagnosis": {k: diagnosis[k] for k in ("key", "level", "title")},
            "recent_occurrences": [{"at": at, "request_id": rid if re.fullmatch(r"[a-fA-F0-9]{6,16}", rid or "") else None}
                                   for at, rid in events]}


async def notification_summary(db, viewer, args):
    start = datetime.now(timezone.utc) - timedelta(hours=args.hours)
    origin = Job.origin == dispatch_origin()
    result = {"jobs_created_since": start}
    for name, model in (("dispatch", Job), ("office", Office)):
        where = [model.created_at >= start]
        if model is Job:
            where.append(origin)
        counts = await db.execute(select(model.status, func.count()).where(*where).group_by(model.status))
        recent = await db.execute(select(model.id, model.status, model.created_at, model.last_error)
                                  .where(*where).order_by(model.created_at.desc(), model.id.desc()).limit(20))
        result[name] = {"by_job_status": dict(counts.all()), "recent_events": [
            {"event_id": i, "status": status, "created_at": t, "reason": tracking.safe_reason(reason)}
            for i, status, t, reason in recent]}
    devices = await db.execute(select(Delivery.status, func.count(), func.count(Delivery.accepted_at),
        func.count(Delivery.received_at), func.count(Delivery.opened_at)).join(Job, Job.id == Delivery.job_id)
        .where(origin, Job.created_at >= start).group_by(Delivery.status))
    result["dispatch_devices"] = [{"status": s, "devices": n, "accepted": a, "receipt": r, "click": c}
                                  for s, n, a, r, c in devices]
    return result


async def notification_detail(db, viewer, args):
    data = await tracking.event_detail(args.source, args.event_id, args.offset, db, "", viewer)
    fields = ("status", "display_status", "transport", "attempts", "accepted_at", "received_at", "opened_at", "last_error")
    return {"source": args.source, "event_id": args.event_id, "has_more": data["has_more"],
            "devices": [{k: item.get(k) for k in fields} for item in data["items"]],
            **{k: data[k] for k in ("no_device_count", "target_count", "last_error", "attempts") if k in data}}


TOOLS = {
    "error_summary": (Window, error_summary, "تعداد رخدادهای ثبت‌شده و گروه‌های پرتکرار، مقایسه با بازه قبلی؛ hours از ۱ تا ۱۶۸."),
    "error_group_detail": (ErrorGroup, error_detail, "تشخیص احتمالی پرتال، مسیر، کلاس خطا و زمان تکرار یک گروه."),
    "notification_summary": (Window, notification_summary, "وضعیت اعلان‌های ایجادشده در بازه، صف عمومی و اتوماسیون، شناسه رویدادها و رسیدهای عمومی."),
    "notification_event_detail": (Event, notification_detail, "پیگیری یک رویداد و مسیر دستگاه‌ها؛ پذیرش سرویس، رسید گوشی و کلیک جدا هستند. صفحه بعد offset + 30."),
}


class ManagementWindow(Window):
    site_id: int | None = Field(None, gt=0)


async def management_summary(db, viewer, args):
    """شمارش درخواست‌های ثبت‌شده در بازه، به تفکیک وضعیت فعلی و مجوز ماژول."""
    from app.models.advance import AdvanceRequest
    from app.models.loan import LoanRequest

    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=args.hours)
    reports = {}
    for module, model in (("loans", LoanRequest), ("advances", AdvanceRequest)):
        sites = await tracking.report_sites(db, viewer, (module + ".view", module + ".finance"))
        if sites == set() or (sites is not None and args.site_id is not None and args.site_id not in sites):
            continue
        query = select(model.status, func.count()).where(model.created_at >= start, model.created_at < now)
        if args.site_id is not None:
            query = query.where(model.site_id == args.site_id)
        elif sites is not None:
            query = query.where(model.site_id.in_(sites))
        reports[module] = dict((await db.execute(query.group_by(model.status))).all())
    return {"from": start, "until": now, "requested_site_id": args.site_id,
            "current_status_of_requests_created_in_window": reports}


async def server_resources(db, viewer, args):
    """نمونه‌های واقعی ثبت‌شده با زمان آخرین نمونه و اوج مصرف در بازه."""
    from app.models.server_stat import ServerStat

    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=args.hours)
    fields = ("cpu_percent", "ram_percent", "disk_percent")
    bounds = (ServerStat.recorded_at >= start, ServerStat.recorded_at < now)
    peaks = (await db.execute(select(func.count(ServerStat.id),
        *(func.max(getattr(ServerStat, key)) for key in fields)).where(*bounds))).one()
    latest = await db.scalar(select(ServerStat).where(*bounds).order_by(
        ServerStat.recorded_at.desc(), ServerStat.id.desc()).limit(1))
    return {"from": start, "until": now, "sample_count": peaks[0],
            "peak": dict(zip(fields, peaks[1:])),
            "latest": {k: getattr(latest, k) for k in ("recorded_at", *fields)} if latest else None}


TOOLS.update({
    "management_summary": (ManagementWindow, management_summary,
        "آمار وام و مساعده ثبت‌شده در بازه به تفکیک وضعیت فعلی، در سایت‌های مجاز هر ماژول. ماژول غایب یعنی خارج از دسترسی."),
    "server_resources": (Window, server_resources,
        "آخرین نمونه و اوج مصرف CPU، حافظه و دیسک در بازه. تازگی داده را با recorded_at و sample_count بسنج."),
})


from app.services.mcp_evidence import TOOLS as EVIDENCE_TOOLS

TOOLS.update(EVIDENCE_TOOLS)
