"""Finance-only, site-scoped review. No notice creation or dispatch on replay."""

from typing import Annotated
import asyncio, hmac, io, json, time
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy.exc import IntegrityError
from app.services.payroll_batch import scoped, worklist, commit_batch, current_month
from app.core.loan_rules import parse_month
from app.core.config import get_settings
from app.core.deps import get_current_user
from app.core.family_rules import to_english_digits
from app.core.payroll_loans import project
from app.db.session import get_db
from app.models.notice import Notice
from app.models.payroll_receipt import PayrollReceipt as Receipt
from app.services.loan_service import LoanService
from app.services.payroll_matching import LABELS, evaluate, snapshot
from app.services.payroll_service import parse_payroll_file, PayrollParseError

router = APIRouter()


async def authorize(db, user, site_id):
    from app.api.v1.endpoints.loans import _require

    await _require(db, user, site_id, "loans.finance")


def filters(code, month, notices):
    code = to_english_digits(code.strip())
    month = to_english_digits(month.strip())
    if month:
        period = parse_month(month)
        if not period:
            raise HTTPException(400, "دوره باید سال و ماه شمسی باشد")
        month = "%04d/%02d" % period
    try:
        selected = sorted(set(int(x) for x in notices.split(",") if x))
        if any(n < 1 or n > 2147483647 for n in selected):
            raise ValueError
    except ValueError:
        raise HTTPException(400, "شناسه اطلاعیه نامعتبر است")
    return code, month, selected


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
    notices: str = "",
    history: bool = False,
    replace: bool = False,
    include_new: bool = True,
):
    await authorize(db, user, site_id)
    code, month, selected = filters(code, month, notices)
    result, _ = await worklist(
        db, site_id, code, month, [] if history else selected, history, replace=replace, include_new=include_new
    )
    rows = [r for r in result["items"] if not state or r["state"] == state]
    if export:
        import openpyxl

        wb = openpyxl.Workbook(write_only=True)
        ws = wb.create_sheet("اقساط")
        keys = [
            "code",
            "name",
            "month",
            "loan",
            "seq",
            "count",
            "amount",
            "expected",
            "deduction",
            "balance",
            "notice",
            "label",
        ]
        ws.append(
            [
                "کد پرسنلی",
                "نام",
                "دوره",
                "وام",
                "قسط",
                "تعداد",
                "مبلغ",
                "مانده جدول",
                "کسر فیش",
                "مانده فیش",
                "اطلاعیه",
                "وضعیت",
            ]
        )
        for row in rows:
            values = []
            for key in keys:
                v = row[key]
                if isinstance(v, str):
                    v = openpyxl.cell.WriteOnlyCell(ws, value=v)
                    v.data_type = "s"
                values.append(v)
            ws.append(values)
        buf = io.BytesIO()
        wb.save(buf)
        return Response(
            buf.getvalue(),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Cache-Control": "no-store", "Content-Disposition": "attachment; filename=loan-review.xlsx"},
        )
    return dict(result, total=len(rows), items=rows[(page - 1) * 25 : page * 25])


@router.post("/admin/sites/{site_id}/payroll-review/batch/preview")
async def preview_batch(
    site_id: int,
    code: str = Form(""),
    month: str = Form(""),
    notices: str = Form(""),
    file_ids: str = Form(""),
    originals: list[UploadFile] | None = File(None),
    db=Depends(get_db),
    user=Depends(get_current_user),
    replace: Annotated[bool, Form()] = False,
    include_new: Annotated[bool, Form()] = True,
    picks: Annotated[str, Form()] = "{}",
):
    await authorize(db, user, site_id)
    code, month, selected = filters(code, month, notices)
    if not selected and not month:
        raise HTTPException(400, "دوره یا اطلاعیه را انتخاب کنید")
    files = {}
    try:
        ids = [int(x) for x in file_ids.split(",") if x]
        if len(set(ids)) != len(ids) or len(ids) != len(originals or []) or not set(ids) <= set(selected):
            raise ValueError("فایل‌ها را به اطلاعیه مربوط وصل کنید")
        if ids:
            allowed = set(
                (
                    await db.scalars(
                        scoped(site_id)
                        .with_only_columns(Receipt.notice_id)
                        .where(Notice.is_deleted.is_(False), Receipt.notice_id.in_(ids))
                        .distinct()
                    )
                ).all()
            )
            if allowed != set(ids):
                raise HTTPException(403, "فایل به اطلاعیه مجاز این سایت تعلق ندارد")
        for nid, file in zip(ids, originals or []):
            raw = await file.read(32 * 1024 * 1024 + 1)
            if len(raw) > 32 * 1024 * 1024:
                raise HTTPException(413, "حجم فایل زیاد است")
            items = await asyncio.to_thread(parse_payroll_file, file.filename or "", raw)
            files[nid] = {}
            for item in items:
                files[nid][item.code] = item if item.code not in files[nid] else None
        try:
            choices = json.loads(picks)
        except ValueError:
            raise ValueError("انتخاب ردیف نامعتبر است") from None
        if not isinstance(choices, dict) or any(
            not k.isdigit() or type(v) != int or v < 1 for k, v in choices.items()
        ):
            raise ValueError("انتخاب ردیف نامعتبر است")
        result, actions = await worklist(
            db, site_id, code, month, selected, False, files, replace, include_new, choices
        )
    except PayrollParseError as exc:
        raise HTTPException(400, "خواندن فایل اصلی ممکن نشد") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    if set(selected) - {x["id"] for x in result["notices"]}:
        raise HTTPException(409, "یک اطلاعیه دیگر در محدوده اقساط انتخابی نیست. فهرست را تازه کنید.")
    ts = int(time.time())
    proof = signature(["batch-v23", user.id, site_id, actions], ts) if actions else None
    return dict(result, actions=actions, stamp=ts, proof=proof)


class Confirmation(BaseModel):
    stamp: int
    actions: list[dict]
    proof: str
    approve_replacements: bool = False


@router.post("/admin/sites/{site_id}/payroll-review/batch/confirm")
async def confirm_batch(site_id: int, payload: Confirmation, db=Depends(get_db), user=Depends(get_current_user)):
    await authorize(db, user, site_id)
    actions = payload.actions
    if (
        not actions
        or not 0 <= int(time.time()) - payload.stamp <= 600
        or not payload.proof.isascii()
        or not hmac.compare_digest(
            payload.proof, signature(["batch-v23", user.id, site_id, actions], payload.stamp)
        )
    ):
        raise HTTPException(409, "پیش‌نمایش معتبر نیست یا منقضی شده است")
    if any(p[4] != "new" for a in actions for p in a["pairs"]) and not payload.approve_replacements:
        raise HTTPException(409, "جایگزینی نیازمند تأیید صریح مالی است")
    try:
        count = await commit_batch(db, site_id, user.id, actions)
    except (ValueError, IntegrityError) as exc:
        await db.rollback()
        raise HTTPException(409, "اطلاعات تغییر کرد. هیچ پرداختی از این گروه ثبت نشد. دوباره بررسی کنید.") from exc
    return {"paid": count, "receipts": len(actions)}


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
    if data.get("month") and data["month"] > current_month():
        raise HTTPException(409, "سررسید قسط نرسیده است")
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
        if state not in ("paid", "partial") or actual != pairs:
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
