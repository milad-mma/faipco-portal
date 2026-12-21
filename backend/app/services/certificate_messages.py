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
PREVIOUS = {k: v[2] for k, v in EVENTS.items()}
for event, (title, body) in NOTICES.items():
    PREVIOUS[event + "_title"] = title
    PREVIOUS[event + "_body"] = body
EVENTS["pending"] = (
    "در انتظار اقدام",
    EVENTS["pending"][1],
    "درخواست «{kind}» برای {name} در انتظار اقدام شماست.",
)
EVENTS["transit"] = (
    "صدور مرکزی یا ارجاع دریافت",
    EVENTS["transit"][1],
    "نسخهٔ فیزیکی «{kind}» {name} در انتظار دریافت در {pickup_office} است. پس از رسیدن برگه، دریافت آن را ثبت کنید.",
)
EVENTS["review"] = (
    "درخواست ابطال",
    EVENTS["review"][1],
    "درخواست ابطال «{kind}» {name} در انتظار بررسی شماست.",
)
EVENTS["denied"] = (
    "رد ابطال",
    EVENTS["denied"][1],
    "{name}، درخواست ابطال «{kind}» شما رد شد. دلیل را در گردش درخواست ببینید.",
)
EVENTS["rejected"] = (
    "رد درخواست",
    EVENTS["rejected"][1],
    "{name}، درخواست «{kind}» شما رد شد. دلیل را در گردش درخواست ببینید.",
)
EVENTS["issued"] = (
    "آمادهٔ تحویل",
    EVENTS["issued"][1],
    "{name}، «{kind}» شما آمادهٔ تحویل است. برای دریافت حضوری به {pickup_office} مراجعه کنید.",
)
EVENTS["delivered"] = (
    "ثبت تحویل حضوری",
    EVENTS["delivered"][1],
    "{name}، تحویل حضوری «{kind}» شما ثبت شد.",
)
EVENTS["returned"] = (
    "برگشت برای اصلاح",
    EVENTS["returned"][1],
    "{name}، درخواست «{kind}» شما برای اصلاح برگشت خورد. پس از مشاهدهٔ دلیل، درخواست را اصلاح و دوباره ارسال کنید.",
)
EVENTS["void"] = ("ابطال", EVENTS["void"][1], "{name}، درخواست «{kind}» شما ابطال شد.")
NOTICES["issued"] = (
    "گواهی شما آمادهٔ تحویل است",
    "«{kind}» شما آمادهٔ دریافت حضوری است. برای دریافت، به {pickup_office} مراجعه کنید.",
)
NOTICES["rejected"] = (
    "درخواست گواهی شما رد شد",
    "درخواست «{kind}» شما رد شد. دلیل رد در گردش درخواست ثبت شده است.",
)
NOTICES["returned"] = (
    "درخواست گواهی شما نیاز به اصلاح دارد",
    "دلیل برگشت را در گردش درخواست ببینید و پس از اصلاح اطلاعات، درخواست «{kind}» را دوباره ارسال کنید.",
)
NOTICES["void"] = (
    "درخواست گواهی شما ابطال شد",
    "درخواست «{kind}» شما ابطال شد. برای پیگیری، وضعیت را در پرتال ببینید.",
)
NOTICES["denied"] = (
    "درخواست ابطال گواهی رد شد",
    "درخواست ابطال «{kind}» شما رد شد. دلیل را در گردش درخواست ببینید.",
)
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
        if (
            k not in DEFAULTS
            or not v
            or not v.strip()
            or v in (old.get(k), PREVIOUS.get(k))
        ):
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
        if event in ("issued", "transit"):
            variables["pickup_office"] = "محل دریافت در سایت مبدأ"
        rows.append(
            dict(
                key=key,
                event=event,
                part=part or "push",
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


def render(text, r, office="منابع انسانی مبدأ", event=None):
    values = {
        "id": str(r.id),
        "pickup_office": office,
        "kind": (
            "گواهی اشتغال به کار"
            if r.info["kind"] == "employment"
            else "گواهی کسر از حقوق"
        ),
        "name": r.info.get("name") or "پرسنل",
    }
    if (
        event == "denied"
        and r.state == "issued"
        and not (
            not r.info.get("origin_delivery")
            and any(
                h.get("stage") == "issueHQ" and h["action"] == "issue"
                for h in r.history
            )
        )
    ):
        text += " گواهی همچنان آمادهٔ تحویل است. برای دریافت حضوری به {pickup_office} مراجعه کنید."
    return re.sub(r"\{(id|kind|name|pickup_office)\}", lambda m: values[m[1]], text)


def publish_result(db, r, user, key, messages, office="منابع انسانی مبدأ"):
    if key not in NOTICES:
        return
    # The same action already has one durable, deep-linked push job.
    notice = Notice(
        sender_id=user.id,
        title=render(messages[key + "_title"], r, office)[:255],
        body=render(messages[key + "_body"], r, office, key),
        priority=NoticePriority.normal,
        status=NoticeStatus.published,
        notice_type=NoticeType.normal,
        publish_at=datetime.now(timezone.utc),
        targets=[
            NoticeTarget(target_type=NoticeTargetType.employee, target_id=r.employee_id)
        ],
    )
    db.add(notice)
    return notice
