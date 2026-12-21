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

OLD_EVENTS = {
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
OLD_NOTICES = {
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
EVENTS = {
    "pending": (
        "در انتظار اقدام",
        "مسئول مرحله جاری",
        "درخواست {kind} برای {name} در انتظار اقدام شماست.",
    ),
    "transit": (
        "صدور در دفتر مرکزی",
        "منابع انسانی سایت مبدأ",
        "{kind} برای {name} در دفتر مرکزی صادر شد. پس از رسیدن نسخه فیزیکی، دریافت را ثبت کنید.",
    ),
    "review": (
        "درخواست ابطال",
        "منابع انسانی سایت مبدأ",
        "{name} درخواست ابطال {kind} دارد.",
    ),
    "denied": (
        "رد ابطال",
        "درخواست‌دهنده",
        "{name}، درخواست ابطال {kind} رد شد. دلیل را در گردش ببینید.",
    ),
    "rejected": ("رد درخواست", "درخواست‌دهنده", "{name}، درخواست {kind} رد شد."),
    "issued": (
        "آماده تحویل",
        "درخواست‌دهنده",
        "{name}، {kind} آماده تحویل است. به منابع انسانی سایت خود مراجعه کنید.",
    ),
    "delivered": ("تحویل حضوری", "درخواست‌دهنده", "{name}، تحویل حضوری {kind} ثبت شد."),
    "returned": (
        "بازگشت برای اصلاح",
        "درخواست‌دهنده",
        "{name}، درخواست {kind} نیاز به اصلاح دارد.",
    ),
    "void": ("ابطال", "درخواست‌دهنده", "{name}، درخواست {kind} باطل شد."),
}
NOTICES = {
    "issued": (
        "گواهی شما آماده تحویل است",
        "برای دریافت {kind} به منابع انسانی سایت خود مراجعه کنید.",
    ),
    "rejected": (
        "درخواست گواهی رد شد",
        "درخواست {kind} رد شد. دلیل را در گردش درخواست ببینید.",
    ),
    "returned": (
        "درخواست گواهی نیاز به اصلاح دارد",
        "لطفاً درخواست {kind} را اصلاح و دوباره ارسال کنید.",
    ),
    "void": ("ابطال گواهی", "درخواست {kind} باطل شد."),
    "denied": (
        "درخواست ابطال رد شد",
        "دلیل رد ابطال {kind} را در گردش درخواست ببینید.",
    ),
}
DEFAULTS = {k: v[2] for k, v in EVENTS.items()}
for event, (title, body) in NOTICES.items():
    DEFAULTS[event + "_title"] = title
    DEFAULTS[event + "_body"] = body


def normalized(saved):
    old = {k: v[2] for k, v in OLD_EVENTS.items()}
    for k, (title, body) in OLD_NOTICES.items():
        old[k + "_title"] = title
        old[k + "_body"] = body
    result = DEFAULTS.copy()
    for k, v in saved.items():
        if k not in DEFAULTS or not v or v == old.get(k):
            continue
        v = re.sub(r"(?:شماره\s*)?\{serial\}", "", v)
        if k.partition("_")[0] not in ("pending", "transit", "review"):
            v = re.sub(r"(?:شماره\s*)?\{id\}", "", v)
        result[k] = v.strip() or DEFAULTS[k]
    return result


def templates(messages):
    rows = []
    for key, default in DEFAULTS.items():
        event, _, part = key.partition("_")
        when, recipient, _ = EVENTS[event]
        prefix = {"": "اعلان", "title": "عنوان اطلاعیه", "body": "متن اطلاعیه"}[part]
        variables = {"name": "نام و نام خانوادگی درخواست‌دهنده", "kind": "نوع گواهی"}
        if event in ("pending", "transit", "review"):
            variables["id"] = "شماره درخواست"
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
        "name": r.info.get("name") or "پرسنل",
    }
    return re.sub(r"\{(id|kind|name)\}", lambda m: values[m[1]], text)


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
