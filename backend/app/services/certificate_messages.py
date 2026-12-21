"""Certificate templates and employee-scoped notices. Push is queued by the workflow."""

import re
from datetime import datetime, timezone
from app.models.notice import (
    Notice,
    NoticeTarget,
    NoticeTargetType,
    NoticePriority,
    NoticeStatus,
    NoticeType,
)

EVENTS = {
    "pending": (
        "در انتظار اقدام",
        "مسئول مرحله جاری",
        "درخواست گواهی شماره {id} در انتظار اقدام شماست.",
    ),
    "rejected": (
        "رد درخواست",
        "درخواست‌دهنده",
        "درخواست گواهی شماره {id} رد شد. دلیل را در درخواست ببینید.",
    ),
    "issued": (
        "صدور گواهی",
        "درخواست‌دهنده",
        "گواهی شماره {id} آماده تحویل حضوری است.",
    ),
    "delivered": ("تحویل حضوری", "درخواست‌دهنده", "تحویل گواهی درخواست {id} ثبت شد."),
    "returned": (
        "بازگشت برای اصلاح",
        "درخواست‌دهنده",
        "درخواست گواهی شماره {id} نیاز به اصلاح دارد.",
    ),
    "void": ("ابطال", "درخواست‌دهنده", "گواهی مربوط به درخواست شماره {id} باطل شد."),
}
NOTICES = {
    "issued": (
        "گواهی شما آماده تحویل است",
        "درخواست شماره {id} برای {kind} صادر شد. برای دریافت گواهی شماره {serial} به منابع انسانی مراجعه کنید.",
    ),
    "rejected": (
        "درخواست گواهی شما رد شد",
        "درخواست شماره {id} برای {kind} رد شد. دلیل رد را در جزئیات درخواست مشاهده کنید.",
    ),
    "returned": (
        "درخواست گواهی نیاز به اصلاح دارد",
        "لطفاً درخواست شماره {id} برای {kind} را در کارتابل درخواست اصلاح و دوباره ارسال کنید.",
    ),
    "void": (
        "گواهی شما باطل شد",
        "گواهی شماره {serial} مربوط به درخواست {id} باطل شد. برای پیگیری به منابع انسانی مراجعه کنید.",
    ),
}
DEFAULTS = {k: v[2] for k, v in EVENTS.items()}
for event, (title, body) in NOTICES.items():
    DEFAULTS[event + "_title"] = title
    DEFAULTS[event + "_body"] = body


def templates(messages):
    rows = []
    for key, default in DEFAULTS.items():
        event, _, part = key.partition("_")
        when, recipient, _ = EVENTS[event]
        prefix = {"": "اعلان", "title": "عنوان اطلاعیه", "body": "متن اطلاعیه"}[part]
        variables = {"id": "شماره درخواست", "kind": "نوع گواهی"}
        if event in {"issued", "delivered", "void"}:
            variables["serial"] = "شماره گواهی"
        rows.append(
            dict(
                key=key,
                label=prefix + " · " + when,
                when=when,
                recipient=recipient,
                default=default,
                text=messages.get(key) or default,
                vars=variables,
                max_length={"": 300, "title": 200, "body": 2000}[part],
            )
        )
    return rows


def render(text, r):
    values = {
        "id": str(r.id),
        "kind": (
            "گواهی اشتغال به کار"
            if r.info["kind"] == "employment"
            else "گواهی کسر از حقوق"
        ),
        "serial": r.serial_no or "—",
    }
    return re.sub(r"\{(id|kind|serial)\}", lambda m: values[m[1]], text)


def publish_result(db, r, user, key, messages):
    if key not in NOTICES:
        return
    # The same action already has one durable, deep-linked push job.
    db.add(
        Notice(
            sender_id=user.id,
            title=render(messages[key + "_title"], r)[:255],
            body=render(messages[key + "_body"], r),
            priority=NoticePriority.normal,
            status=NoticeStatus.published,
            notice_type=NoticeType.normal,
            publish_at=datetime.now(timezone.utc),
            targets=[
                NoticeTarget(
                    target_type=NoticeTargetType.employee, target_id=r.employee_id
                )
            ],
        )
    )
