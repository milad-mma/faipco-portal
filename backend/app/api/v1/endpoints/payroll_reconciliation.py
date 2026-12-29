"""Finance-only, site-scoped review. No notice creation or dispatch on replay."""

import asyncio, hmac, io, json, time
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlalchemy import select, func, or_
from app.core.config import get_settings
from app.core.deps import get_current_user
from app.core.family_rules import to_english_digits
from app.core.payroll_loans import project
from app.db.session import get_db
from app.models.employee import Employee
from app.models.notice import Notice, NoticeType
from app.models.payroll_receipt import PayrollReceipt as Receipt
from app.services.loan_service import LoanService
from app.services.payroll_matching import LABELS, evaluate, snapshot
from app.services.payroll_service import parse_payroll_file, PayrollParseError

router = APIRouter()


async def authorize(db, user, site_id):
    from app.api.v1.endpoints.loans import _require

    await _require(db, user, site_id, "loans.finance")


def scoped(site_id):
    return (
        select(Receipt, Notice.is_deleted)
        .join(Employee, Employee.id == Receipt.employee_id)
        .join(Notice, Notice.id == Receipt.notice_id)
        .where(
            Employee.site_id == site_id,
            Employee.personnel_code == Receipt.source_personnel_code,
            or_(Receipt.loan_site == site_id, Receipt.loan_site.is_(None)),
            Notice.notice_type == NoticeType.payroll,
        )
    )


@router.get("/admin/sites/{site_id}/payroll-review")
async def report(
    site_id: int,
    code: str = "",
    month: str = "",
    state: str = "",
    page: int = Query(1, ge=1),
    export: bool = False,
    db=Depends(get_db),
    user=Depends(get_current_user),
):
    await authorize(db, user, site_id)
    q = scoped(site_id).where(or_(Receipt.loan_result.is_(None), Receipt.loan_result != "empty"))
    if code:
        q = q.where(Receipt.source_personnel_code.startswith(to_english_digits(code.strip()), autoescape=True))
    if state:
        q = q.where(func.coalesce(Receipt.loan_result, "old") == state)
    if month:
        q = q.where(or_(Receipt.loan_month == to_english_digits(month), Receipt.loan_data.is_(None)))
    # Old periods only exist inside variable-format fields_json. Parse in bounded chunks.
    q = q.order_by(Receipt.created_at, Receipt.id)
    if not month:
        total = await db.scalar(select(func.count()).select_from(q.order_by(None).subquery()))
        if not export:
            q = q.offset((page - 1) * 25).limit(25)
    else:
        total = 0
    items = []
    stream = await db.stream(q.execution_options(yield_per=100))
    async for rec, deleted in stream:
        d = snapshot(rec)
        if month:
            if d["month"] != to_english_digits(month):
                continue
            total += 1
            if not export and not (page - 1) * 25 < total <= page * 25:
                continue
        status = rec.loan_result or "old"
        items.append(
            dict(
                id=rec.id,
                notice=rec.notice_id,
                deleted=deleted,
                code=rec.source_personnel_code,
                month=d["month"],
                rows=d["rows"],
                state=status,
                label=LABELS[status],
            )
        )
    if export:
        import openpyxl

        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet("اقساط")
        ws.append(["کد پرسنلی", "اطلاعیه", "دوره", "وضعیت", "مبلغ قسط", "مانده", "حذف شده"])
        for x in items:
            for a, b in x["rows"] or [[None, None]]:
                code_cell = openpyxl.cell.WriteOnlyCell(ws, value=x["code"])
                code_cell.data_type = "s"
                ws.append([code_cell, x["notice"], x["month"], x["label"], a, b, x["deleted"]])
        out = io.BytesIO()
        wb.save(out)
        return Response(
            out.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename=loan-review.xlsx"},
        )
    return dict(items=items, total=total, labels=LABELS)


def signature(body, stamp):
    return hmac.digest(
        get_settings().SECRET_KEY.encode(),
        json.dumps(["payroll-review", stamp, body], sort_keys=True).encode(),
        "sha256",
    ).hex()


@router.post("/admin/sites/{site_id}/payroll-review/{receipt_id}")
async def review(
    site_id: int,
    receipt_id: int,
    token: str = Form(""),
    original: UploadFile | None = File(None),
    db=Depends(get_db),
    user=Depends(get_current_user),
):
    await authorize(db, user, site_id)
    q = scoped(site_id).where(Receipt.id == receipt_id, Notice.is_deleted.is_(False))
    rec = (await db.execute(q)).scalars().one_or_none()
    if not rec:
        raise HTTPException(404, "فیش فعال یافت نشد")
    data = snapshot(rec)
    if original:
        if rec.loan_data or data["state"] != "format":
            raise HTTPException(400, "این فیش به فایل جایگزین نیاز ندارد")
        raw = await original.read(32 * 1024 * 1024 + 1)
        if len(raw) > 32 * 1024 * 1024:
            raise HTTPException(413, "حجم فایل زیاد است")
        try:
            items = await asyncio.to_thread(parse_payroll_file, original.filename or "", raw)
        except PayrollParseError as exc:
            raise HTTPException(400, "فایل نامعتبر") from exc
        matches = [i for i in items if i.code == rec.source_personnel_code]
        if len(matches) != 1 or matches[0].fields != json.loads(rec.fields_json):
            raise HTTPException(409, "فایل با فیش ذخیره‌شده یکسان نیست")
        data = project(matches[0])
    notice = await db.get(Notice, rec.notice_id, with_for_update=True, populate_existing=True)
    if notice.is_deleted:
        raise HTTPException(409, "اطلاعیه حذف شده است")
    rec = (await db.execute(q.execution_options(populate_existing=True))).scalars().one_or_none()
    if not rec:
        raise HTTPException(409, "محدوده فیش تغییر کرده است")
    if rec.loan_data:
        data = snapshot(rec)
    service = LoanService(db)
    state, pairs = await evaluate(service, rec, data, user.id)
    body = [user.id, site_id, rec.id, rec.notice_id, data, pairs, state]
    stamp = int(time.time())
    if token:
        ts, _, sig = token.partition(".")
        if (
            state != "ready"
            or not pairs
            or not ts.isascii()
            or not ts.isdigit()
            or len(ts) > 12
            or not 0 <= stamp - int(ts) <= 600
            or not sig.isascii()
            or not hmac.compare_digest(sig, signature(body, int(ts)))
        ):
            raise HTTPException(409, "نتیجه تغییر کرده است. دوباره پیش‌نمایش بگیرید.")
        rec.loan_site = site_id
        rec.loan_month = data["month"]
        rec.loan_data = json.dumps(data)
        state, actual = await evaluate(service, rec, data, user.id, True)
        if state != "paid" or actual != pairs:
            raise HTTPException(409, "وضعیت قسط تغییر کرد")
        rec.loan_result = state
        await service._commit()
    return dict(
        state=state,
        label=LABELS[state],
        month=data["month"],
        rows=data["rows"],
        pairs=pairs,
        token=f"{stamp}.{signature(body,stamp)}" if state == "ready" else None,
    )
