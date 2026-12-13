"""Rules shared by publishing and anonymous application processing."""

import re
from datetime import datetime
from decimal import Decimal
from typing import Literal
from zoneinfo import ZoneInfo

import jdatetime
from fastapi import HTTPException
from pydantic import BaseModel, Field, ConfigDict, model_validator

FA = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")


def invalid(message):
    raise HTTPException(422, message)


def jalali(value):
    if not isinstance(value, str):
        invalid("تاریخ شمسی معتبر وارد کنید")
    value = value.translate(FA)
    if not re.fullmatch(r"[0-9]{4}/[0-9]{2}/[0-9]{2}", value):
        invalid("قالب تاریخ شمسی معتبر نیست")
    try:
        jdatetime.date(*map(int, value.split("/")))
    except ValueError:
        invalid("روز انتخاب‌شده در تقویم وجود ندارد")
    return value


def today():
    local = datetime.now(ZoneInfo("Asia/Tehran")).date()
    return jdatetime.date.fromgregorian(date=local).strftime("%Y/%m/%d")


def normalize_question(field):
    # Recognize older recruitment fields, including renamed copies of mobile fields.
    if not isinstance(field, dict):
        return field
    label = re.sub(r"[\s\u200c\u200f:*()]+", "", str(field.get("label", "")).replace("ك", "ک").replace("ي", "ی"))
    if field.get("type") == "national_id" or (
        field.get("type") in ("text", "digits", "number")
        and label in {"کدملی", "شمارهملی", "کدملیمتقاضی", "شمارهملیمتقاضی", "کدملی۱۰رقمی", "کدملی10رقمی"}
    ):
        return {**field, "type": "national_id", "role": "", "minimum": None, "maximum": None}
    return field


def normalize_form(form):
    if not form:
        return form

    def convert(field):
        field = normalize_question(field)
        if field.get("children"):
            return {**field, "children": [convert(child) for child in field["children"]]}
        return field

    return {**form, "fields": [convert(field) for field in form["fields"]]}


class Question(BaseModel):
    @model_validator(mode="before")
    @classmethod
    def normalize_identifier(cls, value):
        return normalize_question(value)

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    key: str = Field(pattern=r"^[a-z][a-zA-Z0-9_]{0,63}$")
    label: str = Field(min_length=1, max_length=160)
    type: Literal[
        "text",
        "longtext",
        "national_id",
        "digits",
        "number",
        "date",
        "select",
        "multi",
        "yesno",
        "confirm",
        "group",
        "pdf",
    ]
    required: bool = False
    hint: str = Field("", max_length=400)
    section: str = Field("", max_length=120)
    role: Literal["", "name", "mobile"] = ""
    minimum: float | None = Field(None, allow_inf_nan=False)
    maximum: float | None = Field(None, allow_inf_nan=False)
    decimals: int = Field(0, ge=0, le=8)
    min_digits: int | None = Field(None, ge=1, le=26, strict=True)
    max_digits: int | None = Field(None, ge=1, le=26, strict=True)
    # Legacy published forms stored the complete digit string.
    keep_leading_zeros: bool = True
    unit: str = Field("", max_length=30)
    earliest: str = ""
    latest: str = ""
    allow_other: bool = False
    date_rule: Literal["", "past", "future"] = ""
    after: str = ""
    when: str = ""
    equals: str = ""
    options: list[str] = Field(default_factory=list, max_length=100)
    children: list["Question"] = Field(default_factory=list, max_length=30)


class Definition(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    stepped: bool = False
    fields: list[Question] = Field(max_length=100)


def check_fields(fields, nested=False, parent=(), ancestors=()):
    seen = {}
    for index, field in enumerate(fields):
        path = (*parent, index)
        labels = (*ancestors, field.label)
        try:
            _check_question(field, seen, nested, path, labels)
        except HTTPException as exc:
            if not isinstance(exc.detail, str):
                raise
            location = " / ".join(f"{i + 1}. {label}" for i, label in zip(path, labels))
            raise HTTPException(422, {"path": path, "message": f"{location} — {exc.detail}"}) from exc
        seen[field.key] = field


def _check_question(f, seen, nested, path, labels):
    if f.key in seen:
        invalid("شناسهٔ سؤال تکراری است")
    if f.when and f.when not in seen:
        invalid("در بخش نمایش مشروط، یکی از سؤال‌های قبل را انتخاب کنید یا «همیشه نمایش بده» را بزنید.")
    if f.when and f.equals not in (
        ["بله", "خیر"] if seen[f.when].type == "yesno" else seen[f.when].options
    ):
        invalid(f"برای شرط نمایش بر اساس «{seen[f.when].label}»، پاسخ مورد انتظار را از گزینه‌های فعلی آن انتخاب کنید.")
    if f.after and (
        f.after not in seen or seen[f.after].type != "date" or f.type != "date"
    ):
        invalid("مرجع مقایسه تاریخ معتبر نیست")
    if f.type in ("multi", "select") and (
        not f.options
        or len(set(f.options)) != len(f.options)
        or any(not x.strip() or len(x) > 160 for x in f.options)
    ):
        invalid("گزینه‌ها باید مشخص و یکتا باشند")
    if f.minimum is not None and f.maximum is not None and f.minimum > f.maximum:
        invalid("حداقل از حداکثر بیشتر است")
    if f.type == "number":
        if f.min_digits is not None and f.max_digits is not None and f.min_digits > f.max_digits:
            invalid("حداقل تعداد رقم نباید از حداکثر تعداد رقم بیشتر باشد")
        if any(n is not None and n > 18 + f.decimals for n in (f.min_digits, f.max_digits)):
            invalid(f"با این تعداد اعشار، طول عدد نمی‌تواند بیشتر از {18 + f.decimals} رقم باشد")
    if f.type in ("text", "digits", "longtext", "multi", "group"):
        cap = {"group": 20, "multi": 100}.get(f.type, 4000)
        if any(
            n is not None and (n < 0 or not n.is_integer() or n > cap)
            for n in (f.minimum, f.maximum)
        ):
            invalid("محدودهٔ طول یا تعداد معتبر نیست")
    if f.type == "date":
        if f.earliest:
            jalali(f.earliest)
        if f.latest:
            jalali(f.latest)
        if f.earliest and f.latest and f.earliest > f.latest:
            invalid("بازهٔ تاریخ معتبر نیست")
    if f.role and (
        nested
        or f.role == "mobile"
        and f.type != "digits"
        or f.role == "name"
        and f.type != "text"
    ):
        invalid("نقش نام یا موبایل با نوع فیلد سازگار نیست")
    if f.type == "group":
        if nested or not f.children:
            invalid("گروه باید شامل فیلدهای ساده باشد")
        check_fields(f.children, True, path, labels)
    elif f.children or nested and f.type == "pdf":
        invalid("نوع زیر‌فیلد مجاز نیست")


def validate_answers(fields, answers, roles, uploads, prefix):
    if not isinstance(answers, dict) or set(answers) - {f.key for f in fields}:
        invalid("پاسخ ناشناخته در فرم")
    result = {}
    for f in fields:
        if f.when:
            controlling = result.get(f.when)
            if not (
                f.equals in controlling
                if isinstance(controlling, list)
                else controlling == f.equals
            ):
                continue
        v = answers.get(f.key)
        if f.type == "pdf":
            v = uploads.get(prefix + "." + f.key)
        if isinstance(v, str):
            v = v.strip()
        if v is None or v == "" or v == [] or f.type == "confirm" and v is False:
            if f.required:
                invalid(f"{f.label} الزامی است")
            continue
        measure = None
        if f.type in (
            "digits",
            "text",
            "longtext",
            "number",
            "select",
            "yesno",
            "date",
            "pdf",
        ):
            if not isinstance(v, str) or len(v) > 4000:
                invalid(f.label + " نامعتبر است")
        if f.type == "national_id":
            if not isinstance(v, str) or not re.fullmatch("[0-9]{10}", v.translate(FA)):
                invalid(f"{f.label} باید دقیقاً ۱۰ رقم باشد")
            v = v.translate(FA)
        elif f.type in ("text", "longtext", "digits"):
            if f.type == "digits":
                v = v.translate(FA)
                if not re.fullmatch("[0-9]+", v):
                    invalid(f.label + " باید فقط شامل رقم باشد")
            measure = len(v)
        elif f.type == "number":
            v = v.translate(FA).replace("٫", ".")
            if (
                not re.fullmatch(r"-?[0-9]{1,18}(?:\.[0-9]{1,8})?", v)
                or len(v.partition(".")[2]) > f.decimals
            ):
                invalid(f.label + " عدد معتبر نیست")
            if not f.keep_leading_zeros:
                v = re.sub(r"^(-?)0+(?=[0-9])", r"\1", v)
            length = len(v.lstrip("-").replace(".", ""))
            if f.min_digits is not None and length < f.min_digits:
                invalid(f"{f.label} باید حداقل {f.min_digits} رقم داشته باشد")
            if f.max_digits is not None and length > f.max_digits:
                invalid(f"{f.label} باید حداکثر {f.max_digits} رقم داشته باشد")
            measure = Decimal(v)
        elif f.type == "date":
            v = jalali(v)
            if f.earliest and v < f.earliest or f.latest and v > f.latest:
                invalid(f.label + " خارج از بازهٔ تاریخ است")
            if (
                f.date_rule == "past"
                and v > today()
                or f.date_rule == "future"
                and v < today()
                or f.after
                and result.get(f.after, "") > v
            ):
                invalid(f.label + " خارج از بازه است")
        elif f.type == "confirm" and v is not True:
            invalid(f.label + " نیاز به تأیید دارد")
        elif (
            f.type in ("select", "yesno")
            and v not in (f.options if f.type == "select" else ["بله", "خیر"])
            and not (
                f.type == "select"
                and f.allow_other
                and v.startswith("سایر: ")
                and len(v) <= 170
            )
        ):
            invalid(f.label + " گزینهٔ معتبر نیست")
        elif f.type == "multi":
            if (
                not isinstance(v, list)
                or any(
                    x not in f.options
                    and not (
                        isinstance(x, str)
                        and f.allow_other
                        and x.startswith("سایر: ")
                        and x[6:].strip()
                        and len(x) <= 170
                    )
                    for x in v
                )
                or len(v) != len(set(v))
            ):
                invalid(f.label + " انتخاب معتبر نیست")
            measure = len(v)
        elif f.type == "group":
            if not isinstance(v, list) or len(v) > 20:
                invalid("تعداد ردیف‌ها نامعتبر است")
            v = [validate_answers(f.children, row, roles, {}, prefix) for row in v]
            measure = len(v)
        if measure is not None and (
            f.minimum is not None
            and measure < Decimal(str(f.minimum))
            or f.maximum is not None
            and measure > Decimal(str(f.maximum))
        ):
            invalid(f.label + " خارج از محدودهٔ تعیین‌شده است")
        if f.role == "mobile" and not re.fullmatch("09[0-9]{9}", v):
            invalid("شماره همراه معتبر وارد کنید")
        if f.role == "name" and len(v) > 160:
            invalid("نام متقاضی بیشتر از ۱۶۰ نویسه است")
        if f.role:
            roles.setdefault(f.role, v)
        result[f.key] = v
    return result
