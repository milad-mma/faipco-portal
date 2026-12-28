"""
متن اعلان‌های (Push) ماژول‌های «کارتابل درخواست» که مدیر هر سایت از صفحه‌ی همان ماژول تغییر می‌دهد.

- TEMPLATES: همه‌ی اعلان‌ها با متن پیش‌فرض، عنوان، گیرنده، زمان ارسال و متغیرهای قابل استفاده (مثل {amount}).
- متن تغییرداده‌شده‌ی هر سایت در system_settings با کلید «notify_tpl:<ماژول>:<site_id>» (JSON {کلید: متن}) ذخیره
  می‌شود؛ کلیدی که نیست یا خالی است = متن پیش‌فرض. بدون Migration.
- render: متن نهایی؛ متغیرها با replace ساده جایگزین می‌شوند (آکولاد اشتباه در متن مدیر خطا نمی‌دهد).
"""
from __future__ import annotations

import json
import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.system_setting import SystemSetting

logger = logging.getLogger(__name__)

MAX_TEXT = 500
MAX_TITLE = 200
_VIEW = "\nجهت مشاهده روی این پیام بزنید و یا به پرتال سازمانی مراجعه نمائید."
_REVIEW = "\nجهت بررسی روی این پیام بزنید و یا به پرتال سازمانی مراجعه نمائید."
_DETAILS = "\nجهت مشاهده جزئیات روی این پیام بزنید و یا به پرتال سازمانی مراجعه نمائید."

# module → کلید → {label, recipient, when, default, vars}
TEMPLATES: dict[str, dict[str, dict]] = {
    "leave": {
        # متن هر اعلان با نوع درخواست و زمانش (بدون «مرخصی/ماموریت» کلی)
        "leave.cancel_submitted": {
            "label": "ابطال · ثبت ابطال", "recipient": "درخواست‌دهنده",
            "when": "ثبت ابطال", "default": "درخواست «ابطال {type}» شما برای {when} ثبت شد و برای تأیید به سرپرست ارسال شد." + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_supervisor": {
            "label": "ابطال · ابطال در انتظار تصمیم", "recipient": "سرپرست",
            "when": "ابطال در انتظار تصمیم", "default": "درخواست «ابطال {type}» {name} برای {when} در انتظار تصمیم شماست." + _REVIEW,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_forwarded": {
            "label": "ابطال · تأیید سرپرست", "recipient": "درخواست‌دهنده",
            "when": "تأیید سرپرست", "default": "درخواست «ابطال {type}» شما برای {when} توسط سرپرست تأیید شد و برای تأیید نهایی به منابع انسانی ارسال شد." + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_hr": {
            "label": "ابطال · ابطال در انتظار تأیید نهایی", "recipient": "مسئول منابع انسانی",
            "when": "ابطال در انتظار تأیید نهایی", "default": "درخواست «ابطال {type}» {name} برای {when} توسط سرپرست تأیید شد و در انتظار تأیید شماست." + _REVIEW,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_execution": {
            "label": "ابطال · اقدام برای ابطال", "recipient": "مسئول منابع انسانی",
            "when": "اقدام برای ابطال", "default": "درخواست «ابطال {type}» {name} برای {when} در انتظار اقدام شماست." + _REVIEW,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_action": {
            "label": "ابطال · پیگیری ابطال", "recipient": "درخواست‌دهنده",
            "when": "پیگیری ابطال", "default": "درخواست «ابطال {type}» شما برای {when} نیازمند اقدام منابع انسانی است." + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_approved": {
            "label": "ابطال · تأیید نهایی ابطال", "recipient": "درخواست‌دهنده",
            "when": "تأیید نهایی ابطال", "default": "درخواست «ابطال {type}» شما برای {when} تأیید و اعمال شد." + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_rejected": {
            "label": "ابطال · رد ابطال", "recipient": "درخواست‌دهنده",
            "when": "رد ابطال", "default": "درخواست «ابطال {type}» شما برای {when} رد شد.{note}" + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست", "note": "نظر تأییدکننده"},
        },
        "leave.cancel_approved_manager": {
            "label": "ابطال · نتیجه ابطال", "recipient": "سرپرست",
            "when": "نتیجه ابطال", "default": "درخواست «ابطال {type}» {name} برای {when} توسط منابع انسانی تأیید و اعمال شد." + _DETAILS,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.cancel_rejected_manager": {
            "label": "ابطال · رد نهایی ابطال", "recipient": "سرپرست",
            "when": "رد نهایی ابطال", "default": "درخواست «ابطال {type}» {name} برای {when} توسط منابع انسانی رد شد.{note}" + _DETAILS,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست", "note": "نظر تأییدکننده"},
        },
        "leave.waiting": {
            "label":"تأیید بدون اعمال", "recipient":"درخواست‌دهنده", "when":"تأیید ساعتی با کد ۸",
            "default":"درخواست «{type}» شما برای {when} تأیید شد ولی هنوز در کارکرد اعمال نشده است." + _DETAILS,
            "vars":{"type":"نوع درخواست","when":"تاریخ و ساعت درخواست"},
        },
        "leave.approver_new": {
            "label": "درخواست جدید در انتظار تصمیم",
            "recipient": "تأییدکننده (سرپرست) و جانشین فعالش",
            "when": "ثبت هر نوع درخواست (مرخصی، ماموریت، تردد فراموش‌شده، مجوز خروج) یا انتقال آن به تأییدکننده‌ی جدید",
            "default": "درخواست «{type}» {name} برای {when} در انتظار تصمیم شماست." + _REVIEW,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.requester_approved": {
            "label": "تأیید درخواست",
            "recipient": "درخواست‌دهنده",
            "when": "تأیید مرخصی، ماموریت یا مجوز خروج",
            "default": "درخواست «{type}» شما برای {when} تأیید شد." + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست"},
        },
        "leave.requester_rejected": {
            "label": "رد درخواست",
            "recipient": "درخواست‌دهنده",
            "when": "رد مرخصی، ماموریت یا مجوز خروج",
            "default": "درخواست «{type}» شما برای {when} رد شد.{note}" + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت درخواست", "note": "نظر تأییدکننده (اگر نوشته شده)"},
        },
        "leave.forgotten_supervisor": {
            "label": "تردد فراموش‌شده — تأیید سرپرست",
            "recipient": "درخواست‌دهنده",
            "when": "سرپرست تردد فراموش‌شده را تأیید کرد",
            "default": "درخواست «{type}» شما برای {when} توسط سرپرست تأیید شد و برای تأیید نهایی به منابع انسانی ارسال شد."
            + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت تردد"},
        },
        "leave.hr_forgotten_pending": {
            "label": "تردد فراموش‌شده در انتظار منابع انسانی",
            "recipient": "مسئول نیروی انسانی",
            "when": "بعد از تأیید سرپرستِ تردد فراموش‌شده",
            "default": "درخواست «{type}» {name} برای {when} توسط سرپرست تأیید شد و در انتظار تأیید شماست." + _REVIEW,
            "vars": {"type": "نوع درخواست", "name": "نام درخواست‌دهنده", "when": "تاریخ و ساعت تردد"},
        },
        "leave.forgotten_approved": {
            "label": "تردد فراموش‌شده — تأیید نهایی",
            "recipient": "درخواست‌دهنده",
            "when": "منابع انسانی تردد فراموش‌شده را تأیید کرد",
            "default": "درخواست «{type}» شما برای {when} توسط منابع انسانی تأیید و در سیستم حضور و غیاب ثبت شد."
            + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت تردد"},
        },
        "leave.forgotten_rejected": {
            "label": "تردد فراموش‌شده — رد",
            "recipient": "درخواست‌دهنده",
            "when": "رد تردد فراموش‌شده (توسط سرپرست یا منابع انسانی)",
            "default": "درخواست «{type}» شما برای {when} رد شد.{note}" + _DETAILS,
            "vars": {"type": "نوع درخواست", "when": "تاریخ و ساعت تردد", "note": "نظر تأییدکننده (اگر نوشته شده)"},
        },
    },
    "careers": {
        "careers.submitted": {
            "label": "ثبت درخواست استخدام",
            "recipient": "مسئولان تعیین‌شدهٔ آگهی یا مسئولان مجاز استخدام برای درخواست عمومی",
            "when": "پس از ثبت موفق پرونده",
            "default": "درخواست استخدام جدید برای «{position}» ثبت شد. شماره پرونده: {case_id}",
            "vars": {"position": "عنوان موقعیت یا همکاری عمومی", "case_id": "شماره پرونده"},
        },
    },
    "loan": {
        "loan.guarantor_requested": {
            "label": "درخواست ضمانت",
            "recipient": "ضامن",
            "when": "ثبت درخواست یا انتخاب ضامن جایگزین",
            "default": "یک همکار شما را ضامن درخواست وام خود کرده است." + _VIEW,
        },
        "loan.guarantor_declined": {
            "label": "ضامن نپذیرفت",
            "recipient": "درخواست‌دهنده",
            "when": "یکی از ضامن‌ها ضمانت را نپذیرفت",
            "default": "{guarantor} ضمانت وام شما را نپذیرفت؛ ضامن دیگری انتخاب کنید." + _VIEW,
            "vars": {"guarantor": "نام ضامن"},
        },
        "loan.guarantor_left": {
            "label": "ضامن ترک کار کرد",
            "recipient": "درخواست‌دهنده",
            "when": "ضامنی که هنوز تأیید نکرده بود ترک کار کرد",
            "default": "{guarantor} که ضامن وام شما بود ترک کار کرده است؛ ضامن دیگری انتخاب کنید." + _VIEW,
            "vars": {"guarantor": "نام ضامن"},
        },
        "loan.approver_pending": {
            "label": "در انتظار تأیید مدیر",
            "recipient": "مدیر واحد / منابع انسانی / مدیر سایت",
            "when": "نوبت تأیید به او رسید",
            "default": "یک درخواست وام در انتظار تصمیم شماست." + _VIEW,
        },
        "loan.to_finance_queue": {
            "label": "رفتن به صف پرداخت",
            "recipient": "درخواست‌دهنده",
            "when": "همه تأیید کردند",
            "default": "درخواست وام شما تأیید شد و به صف پرداخت واحد مالی رفت." + _VIEW,
        },
        "loan.rejected": {
            "label": "رد درخواست",
            "recipient": "درخواست‌دهنده",
            "when": "رد توسط مدیر واحد، مدیر سایت یا واحد مالی",
            "default": "درخواست وام شما رد شد." + _VIEW,
        },
        "loan.paid": {
            "label": "پرداخت وام",
            "recipient": "درخواست‌دهنده",
            "when": "واحد مالی پرداخت و اقساط را ثبت کرد",
            "default": "وام شما به مبلغ {amount} ریال پرداخت شد؛ جدول اقساط در پرتال است." + _VIEW,
            "vars": {"amount": "مبلغ پرداختی (ریال)"},
        },
        "loan.settled": {
            "label": "تسویه‌ی وام",
            "recipient": "درخواست‌دهنده",
            "when": "آخرین قسط پرداخت شد یا تسویه‌ی یکجا",
            "default": "وام شما تسویه شد." + _VIEW,
        },
    },
    "advance": {
        "advance.approver_pending": {
            "label": "در انتظار تأیید مدیر",
            "recipient": "مدیر واحد / مدیر سایت",
            "when": "نوبت تأیید مساعده به او رسید",
            "default": "یک درخواست مساعده در انتظار تصمیم شماست." + _VIEW,
        },
        "advance.to_finance": {
            "label": "رفتن به واحد مالی",
            "recipient": "درخواست‌دهنده",
            "when": "مدیر واحد و مدیر سایت تأیید کردند",
            "default": "درخواست مساعده‌ی شما تأیید شد و برای تأیید نهایی به واحد مالی رفت." + _VIEW,
        },
        "advance.approved": {
            "label": "تأیید واحد مالی",
            "recipient": "درخواست‌دهنده",
            "when": "واحد مالی تأیید کرد (پیش از ثبت پرداخت)",
            "default": "درخواست مساعده‌ی شما توسط واحد مالی تأیید شد و در نوبت پرداخت است." + _VIEW,
        },
        "advance.rejected": {
            "label": "رد درخواست",
            "recipient": "درخواست‌دهنده",
            "when": "رد توسط مدیر واحد، مدیر سایت یا واحد مالی",
            "default": "درخواست مساعده‌ی شما رد شد." + _VIEW,
        },
        "advance.manual": {
            "label": "ثبت دستی مساعده",
            "recipient": "پرسنل دریافت‌کننده",
            "when": "واحد مالی مساعده را ثبت و تأیید کرد",
            "default": "واحد مالی برای ماه {month} مبلغ {amount} ریال مساعده برای شما ثبت کرد. این مبلغ در انتظار پرداخت است." + _VIEW,
            "vars": {"amount": "مبلغ ثبت‌شده (ریال)", "month": "ماه مساعده"},
        },
        "advance.amount_changed": {
            "label": "تغییر مبلغ مساعده",
            "recipient": "پرسنل دریافت‌کننده",
            "when": "واحد مالی مبلغ را تغییر داد",
            "default": "واحد مالی مبلغ مساعده شما را برای ماه {month} از {old_amount} به {amount} ریال تغییر داد." + _VIEW,
            "vars": {"old_amount": "مبلغ قبلی (ریال)", "amount": "مبلغ جدید (ریال)", "month": "ماه مساعده"},
        },
        "advance.paid": {
            "label": "پرداخت مساعده",
            "recipient": "درخواست‌دهنده",
            "when": "واحد مالی پرداخت را ثبت کرد",
            "default": "مساعده‌ی شما به مبلغ {amount} ریال پرداخت شد." + _VIEW,
            "vars": {"amount": "مبلغ پرداختی (ریال)"},
        },
    },
    "notices": {
        "notices.new": {
            "label": "اطلاعیه‌ی جدید",
            "recipient": "مخاطبان اطلاعیه",
            "when": "انتشار اطلاعیه (و «ارسال دوباره‌ی اعلان»)، از جمله تبریک تولد و اطلاعیه‌های خودکار ماژول‌ها",
            "default": "یک اطلاعیه جدید برای شما ارسال شده است." + _VIEW,
        },
        "notices.payroll": {
            "label": "فیش حقوقی",
            "recipient": "پرسنل دارای فیش",
            "when": "بارگذاری فیش حقوقی توسط حسابداری",
            "default": "یک اطلاعیه جدید برای شما ارسال شده است." + _VIEW,
        },
        "notices.attendance_card": {
            "label": "فیش کارکرد",
            "recipient": "پرسنل دارای فیش کارکرد",
            "when": "بارگذاری فیش کارکرد توسط منابع انسانی",
            "default": "یک اطلاعیه جدید برای شما ارسال شده است." + _VIEW,
        },
    },
    "evaluation": {
        "evaluation.start_title": {
            "label": "عنوان اطلاعیه شروع دوره ارزیابی",
            "recipient": "ارزیاب",
            "when": "یک بار در آغاز دوره برای ارزیاب‌های دارای انتساب",
            "default": "آغاز ارزیابی عملکرد · {period}",
            "vars": {"period": "عنوان دوره"},
        },
        "evaluation.start_body": {
            "label": "متن اطلاعیه شروع دوره ارزیابی",
            "recipient": "ارزیاب",
            "when": "تاریخ‌ها شمسی و به وقت تهران هستند. لینک مستقیم ارزیابی خودکار زیر متن قرار می‌گیرد.",
            "default": (
                "در دوره «{period}» باید عملکرد {count} نفر را ارزیابی کنید.\n"
                "شروع ارزیابی: {start}\nپایان مهلت: {end}\n\n"
                "در داشبورد، «ارزیابی عملکرد» و سپس «ارزیابی پرسنل من» را انتخاب کنید.\n"
                "پس از ثبت نهایی هر ارزیابی، تا زمانی که دوره باز است فقط یک بار می‌توانید آن را ویرایش کنید."
            ),
            "vars": {"period": "عنوان دوره", "count": "تعداد پرسنل این ارزیاب",
                     "start": "تاریخ و ساعت شروع", "end": "تاریخ و ساعت پایان"},
        },
        "evaluation.reminder": {
            "label": "یادآوری ارزیابی انجام‌نشده",
            "recipient": "ارزیاب",
            "when": "یادآوری خودکار نزدیک پایان مهلت دوره",
            "default": "{count} ارزیابی عملکرد انجام‌نشده دارید و مهلت آن رو به پایان است.\nجهت تکمیل روی این پیام بزنید و یا به پرتال سازمانی مراجعه نمائید.",
            "vars": {"count": "تعداد ارزیابی‌های انجام‌نشده"},
        },
        "evaluation.result": {
            "label": "ثبت نتیجه‌ی ارزیابی",
            "recipient": "ارزیابی‌شونده",
            "when": "ثبت نتیجه‌ی ارزیابی عملکرد",
            "default": "نتیجه ارزیابی عملکرد شما ثبت شد." + _VIEW,
        },
    },
    "birthday": {
        "birthday.greeting_title": {
            "label": "عنوان اطلاعیه‌ی خودکار تبریک تولد",
            "recipient": "متولد امروز",
            "when": "ارسال خودکار روزانه‌ی پیام تبریک (متن پیام از «پیام‌های تبریک تولد» انتخاب می‌شود)",
            "default": "تولدت مبارک! 🎉",
        },
        "birthday.reaction": {
            "label": "تبریک همکاران",
            "recipient": "متولد امروز",
            "when": "همکاری روی کارت «متولدین امروز» تبریک گفت",
            "default": "همکارانتان تولد شما را تبریک گفتند." + _VIEW,
        },
        "birthday.reaction_summary": {
            "label": "جمع‌بندی تبریک‌های روز",
            "recipient": "متولد امروز",
            "when": "جمع‌بندی خودکار پایان روز",
            "default": "امروز {count} نفر از همکارانتان تولد شما را تبریک {verb}." + _VIEW,
            "vars": {"count": "تعداد تبریک‌ها", "verb": "«گفت» یا «گفتند»"},
        },
    },
    "feedback": {
        "feedback.referral": {
            "label": "ارجاع پیام",
            "recipient": "مسئول پاسخ",
            "when": "ارجاع یا تغییر مسئول پاسخ",
            "default": "یک پیام از انتقادات و پیشنهادات برای پاسخ به شما ارجاع شد." + _VIEW,
        },
        "feedback.new_message": {
            "label": "پیام جدید انتقادات و پیشنهادات",
            "recipient": "بازبین‌ها",
            "when": "ثبت پیام جدید",
            "default": "پیام جدیدی در انتقادات و پیشنهادات ثبت شده است." + _VIEW,
        },
        "feedback.follow_up": {
            "label": "پاسخ فرستنده در گفتگو",
            "recipient": "بازبین‌ها",
            "when": "فرستنده در یک گفتگوی موجود پاسخ داد",
            "default": "پاسخ جدیدی از فرستنده در یکی از گفتگوهای انتقادات و پیشنهادات ثبت شده است." + _VIEW,
        },
        "feedback.reply": {
            "label": "پاسخ به پیام",
            "recipient": "فرستنده‌ی پیام",
            "when": "ثبت پاسخ بازبین",
            "default": "پاسخی به پیام شما در انتقادات و پیشنهادات ثبت شد.\nبرای مشاهده روی این پیام بزنید.",
        },
    },
    "login_security": {
        "login_security.alert": {
            "label": "هشدار تلاش‌های ناموفق ورود",
            "recipient": "گیرندگان هشدار امنیت ورود",
            "when": "تعداد تلاش ناموفق از آستانه گذشت",
            "default": "هشدار امنیتی: {count} تلاش ناموفق ورود در {minutes} دقیقه‌ی اخیر. گزارش امنیت ورود را بررسی کنید.",
            "vars": {"count": "تعداد تلاش ناموفق", "minutes": "بازه (دقیقه)"},
        },
    },
    "family": {
        "family.approved_title": {
            "label": "عنوان اطلاعیه‌ی تأیید",
            "recipient": "پرسنل",
            "when": "منابع انسانی مشخصات خانوادگی را تأیید کرد (اطلاعیه‌ی خودکار)",
            "default": "مشخصات خانوادگی تأیید شد",
        },
        "family.approved_body": {
            "label": "متن اطلاعیه‌ی تأیید",
            "recipient": "پرسنل",
            "when": "منابع انسانی مشخصات خانوادگی را تأیید کرد (اطلاعیه‌ی خودکار)",
            "default": "مشخصات خانوادگی شما توسط واحد منابع انسانی تأیید شد (تاریخ اثر: {effective_date}).\n{note}",
            "vars": {"effective_date": "تاریخ اثر", "note": "توضیح منابع انسانی (اگر نوشته شده)"},
        },
        "family.rejected_title": {
            "label": "عنوان اطلاعیه‌ی رد",
            "recipient": "پرسنل",
            "when": "منابع انسانی مشخصات خانوادگی را رد کرد (اطلاعیه‌ی خودکار)",
            "default": "مشخصات خانوادگی تأیید نشد",
        },
        "family.returned_title": {
            "label": "عنوان اطلاعیه‌ی بازگشت برای ویرایش",
            "recipient": "پرسنل",
            "when": "منابع انسانی فرم را برای ویرایش برگرداند (اطلاعیه‌ی خودکار)",
            "default": "مشخصات خانوادگی نیاز به ویرایش دارد",
        },
        "family.reject_body": {
            "label": "متن اطلاعیه‌ی رد / بازگشت برای ویرایش",
            "recipient": "پرسنل",
            "when": "رد یا بازگشت برای ویرایش (اطلاعیه‌ی خودکار)",
            "default": "{note}\nلطفاً از پنل کاربری، بخش «مشخصات خانوادگی»، فرم را اصلاح و دوباره ثبت کنید.",
            "vars": {"note": "دلیل منابع انسانی"},
        },
        "family.hr_submitted": {
            "label": "اعلان ثبت فرم (برای منابع انسانی)",
            "recipient": "نفر منابع انسانی سایت (تنظیمات مشخصات خانوادگی)",
            "when": "پرسنل فرم مشخصات خانوادگی را ثبت یا ویرایش کرد (فقط اعلان، بدون اطلاعیه)",
            "default": "{name} فرم مشخصات خانوادگی را ثبت کرد و در انتظار بررسی است." + _VIEW,
            "vars": {"name": "نام پرسنل"},
        },
    },
    # عکس پرسنلی (درخواست پرسنل + تأیید منابع انسانی) — فقط اعلان
    "photo": {
        "photo.hr_new": {
            "label": "درخواست عکس جدید (برای منابع انسانی)",
            "recipient": "کاربران دارای مجوز «بررسی عکس پرسنل» برای سایت آن پرسنل",
            "when": "پرسنل درخواست بارگذاری یا حذف عکس ثبت کرد",
            "default": "درخواست {action} پرسنلی {name} در انتظار بررسی است." + _REVIEW,
            "vars": {"name": "نام پرسنل", "action": "بارگذاری عکس / حذف عکس"},
        },
        "photo.approved": {
            "label": "تأیید درخواست عکس",
            "recipient": "پرسنل",
            "when": "منابع انسانی درخواست عکس را تأیید کرد",
            "default": "درخواست {action} پرسنلی شما توسط واحد منابع انسانی تأیید شد." + _VIEW,
            "vars": {"action": "بارگذاری عکس / حذف عکس"},
        },
        "photo.rejected": {
            "label": "رد درخواست عکس",
            "recipient": "پرسنل",
            "when": "منابع انسانی درخواست عکس را رد کرد",
            "default": "درخواست {action} پرسنلی شما تأیید نشد.\nدلیل: {reason}" + _VIEW,
            "vars": {"action": "بارگذاری عکس / حذف عکس", "reason": "دلیل منابع انسانی"},
        },
    },
    # اتوماسیون اداری (فاز ۳الف) — فقط اعلان، هیچ «اطلاعیه»ای ساخته نمی‌شود
    "automation": {
        "automation.new_letter": {
            "label": "نامه‌ی جدید",
            "recipient": "گیرنده‌ی اصلی نامه",
            "when": "ارسال نامه",
            "default": "نامه‌ی جدید از {sender}: {subject}",
            "vars": {"sender": "نام فرستنده", "subject": "موضوع نامه"},
        },
        "automation.cc": {
            "label": "رونوشت نامه",
            "recipient": "گیرنده‌ی رونوشت",
            "when": "ارسال نامه",
            "default": "رونوشت نامه از {sender}: {subject}",
            "vars": {"sender": "نام فرستنده", "subject": "موضوع نامه"},
        },
        "automation.referral": {
            "label": "ارجاع نامه",
            "recipient": "گیرنده‌ی ارجاع",
            "when": "ارجاع نامه",
            "default": "ارجاع نامه از {sender}: {subject}",
            "vars": {"sender": "نام ارجاع‌دهنده", "subject": "موضوع نامه"},
        },
        "automation.approval": {
            "label": "نوبت تأیید نامه",
            "recipient": "تأییدکننده‌ی مرحله‌ی فعال",
            "when": "ارسال برای تأیید یا تأیید مرحله‌ی قبل",
            "default": "نامه‌ی {sender} در انتظار {action} شما: {subject}",
            "vars": {"sender": "نویسنده", "subject": "موضوع نامه", "action": "پاراف / تأیید / تأیید و امضا"},
        },
        "automation.returned": {
            "label": "برگشت نامه برای اصلاح",
            "recipient": "نویسنده‌ی نامه",
            "when": "تأییدکننده نامه را برای اصلاح برگرداند",
            "default": "نامه‌ی شما برای اصلاح برگشت ({by}): {subject}",
            "vars": {"by": "تأییدکننده", "subject": "موضوع نامه"},
        },
        "automation.cancelled": {
            "label": "ابطال نامه",
            "recipient": "همه‌ی شرکت‌کنندگان نامه",
            "when": "نامه‌ی ثبت‌شده ابطال شد",
            "default": "نامه‌ی {number} ابطال شد ({by}): {subject}",
            "vars": {"number": "شماره‌ی نامه", "by": "ابطال‌کننده", "subject": "موضوع نامه"},
        },
        "automation.transfer": {
            "label": "انتقال کار باز",
            "recipient": "جایگزین",
            "when": "کارهای باز کسی به شما منتقل شد",
            "default": "کار باز نامه‌ی «{subject}» از {from} به شما منتقل شد",
            "vars": {"from": "فرد قبلی", "subject": "موضوع نامه"},
        },
        "automation.confidential": {
            "label": "نامه‌ی محرمانه (متن کلی)",
            "recipient": "گیرنده/رونوشت/ارجاع نامه‌ی محرمانه",
            "when": "ارسال یا ارجاع نامه‌ی محرمانه — بدون موضوع و فرستنده",
            "default": "یک نامه‌ی محرمانه در کارتابل شما",
        },
    },
}


def _module_of(key: str) -> str:
    return key.split(".", 1)[0]


def _setting_key(module: str, site_id: int | None) -> str:
    """site_id=None: متن سراسری (ماژول‌هایی که به سایت وابسته نیستند)."""
    return f"notify_tpl:{module}:{site_id if site_id is not None else 'global'}"

# ماژول‌های سراسری (یک متن برای همه‌ی سایت‌ها) و مجوز لازم برای ویرایش متن‌شان (سراسری)
GLOBAL_MODULES = {
    "notices": "system.settings",
    "evaluation": "performance.periods.manage",
    "birthday": "birthdays.messages",
    "feedback": "feedback.reply",
    "login_security": "system.login_security",
    "family": "family.manage",
    "photo": "photo.approve",
}


async def _overrides(db: AsyncSession, module: str, site_id: int | None) -> dict[str, str]:
    row = (
        await db.execute(select(SystemSetting).where(SystemSetting.key == _setting_key(module, site_id)))
    ).scalar_one_or_none()
    if row is None:
        return {}
    try:
        data = json.loads(row.value)
        return {k: v for k, v in data.items() if isinstance(v, str) and v.strip()} if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _fill(text: str, values: dict) -> str:
    import re
    # Substitute only placeholders present in the original template; a value
    # containing another placeholder must remain literal text.
    return re.sub(r"\{([A-Za-z_][A-Za-z_0-9]*)\}",
                  lambda m: str(values[m.group(1)]) if m.group(1) in values else m.group(0), text)


class TemplateError(ValueError):
    """متن نامعتبر (مثلاً طولانی‌تر از سقف)؛ پیام فارسی برای کاربر."""


def max_len(key: str) -> int:
    """عنوان اطلاعیه (کلیدهای *_title) کوتاه‌تر از متن اعلان است."""
    return MAX_TITLE if key.endswith("_title") else MAX_TEXT


async def get_text(site_id: int | None, key: str) -> str:
    """
    متن خام قالب key (متن سایت/سراسری، وگرنه پیش‌فرض) — بدون جایگزینی متغیرها. با Session جدا و کوتاه‌عمر خوانده
    می‌شود تا روی تراکنش فراخواننده (Autoflush، تراکنش خطادار، قفل) هیچ اثری نگذارد؛ هر خطایی ← متن پیش‌فرض.
    """
    from app.db.session import AsyncSessionLocal

    module = _module_of(key)
    default = TEMPLATES[module][key]["default"]
    try:
        async with AsyncSessionLocal() as read_db:
            return (await _overrides(read_db, module, site_id)).get(key) or default
    except Exception:  # noqa: BLE001 - اعلان نباید به‌خاطر خواندن تنظیمات از دست برود
        logger.exception("خواندن متن اعلان سفارشی ناموفق بود")
        return default


def fill(text: str, **values) -> str:
    """جایگزینی متغیرها در متن خام get_text (برای حلقه‌ها: یک بار get_text، برای هر نفر fill)."""
    return _fill(text, values).strip()[:MAX_TEXT]


async def render(db: AsyncSession | None, site_id: int | None, key: str, **values) -> str:
    """
    متن نهایی اعلان key برای سایت با جایگزینی متغیرها. هیچ‌وقت خطا نمی‌دهد. db فقط برای سازگاری امضا است؛
    خواندن با Session جدا انجام می‌شود (get_text).
    """
    return fill(await get_text(site_id, key), **values)[:max_len(key)]


async def list_templates(db: AsyncSession, module: str, site_id: int | None) -> list[dict]:
    overrides = await _overrides(db, module, site_id)
    return [
        {
            "key": key,
            "label": t["label"],
            "recipient": t["recipient"],
            "when": t["when"],
            "default": t["default"],
            "max_length": max_len(key),
            "text": overrides.get(key) or t["default"],
            "customized": key in overrides,
            "vars": t.get("vars", {}),
        }
        for key, t in TEMPLATES[module].items()
    ]


async def save_templates(db: AsyncSession, module: str, site_id: int | None, texts: dict[str, str | None]) -> list[dict]:
    """
    texts: {کلید: متن}؛ متن خالی یا برابر پیش‌فرض = برگشت به پیش‌فرض. کلید ناشناخته نادیده گرفته می‌شود.
    متن طولانی‌تر از سقف ← TemplateError. ردیف تنظیمات قفل می‌شود تا دو ذخیره‌ی هم‌زمان تغییرات هم را پاک نکنند.
    """
    from sqlalchemy.dialects.postgresql import insert as pg_insert

    known = TEMPLATES[module]
    skey = _setting_key(module, site_id)
    # ساخت ردیف خالی اگر نیست (بدون خطای یکتایی هم‌زمان) و قفل آن
    await db.execute(pg_insert(SystemSetting).values(key=skey, value="{}").on_conflict_do_nothing(index_elements=["key"]))
    row = (
        await db.execute(
            select(SystemSetting)
            .where(SystemSetting.key == skey)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one()
    try:
        data = json.loads(row.value or "{}")
        current = {k: v for k, v in data.items() if isinstance(v, str) and v.strip()} if isinstance(data, dict) else {}
    except ValueError:
        current = {}
    for key, text in texts.items():
        if key not in known:
            continue
        value = (text or "").strip()
        if len(value) > max_len(key):
            await db.rollback()
            raise TemplateError(f"متن «{known[key]['label']}» حداکثر {max_len(key)} نویسه است")
        if not value or value == known[key]["default"]:
            current.pop(key, None)
        else:
            current[key] = value
    if current:
        row.value = json.dumps(current, ensure_ascii=False)
    else:
        await db.delete(row)
    await db.commit()
    return await list_templates(db, module, site_id)
