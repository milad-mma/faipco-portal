import pytest
from fastapi import HTTPException
from app.core.career_forms import (
    Definition,
    Question,
    check_fields,
    validate_answers,
    jalali,
)


def validate(spec, answers):
    fields = [Question(**f) for f in spec]
    check_fields(fields)
    return validate_answers(fields, answers, {}, {}, "1")


def test_local_digits_and_precision():
    fields = [
        dict(
            key="amount", label="معدل", type="number", minimum=0, maximum=20, decimals=2
        ),
        dict(key="tel", label="موبایل", type="digits", role="mobile", required=True),
    ]
    assert validate(fields, {"amount": "۱۸٫۷۵", "tel": "۰۹۱۲۳۴۵۶۷۸۹"}) == {
        "amount": "18.75",
        "tel": "09123456789",
    }
    with pytest.raises(HTTPException):
        validate(fields, {"amount": "20.01", "tel": "09123456789"})


def test_date_and_repeating_conditions():
    specs = [
        dict(key="work", label="سابقه", type="yesno"),
        dict(
            key="jobs",
            label="سوابق",
            type="group",
            when="work",
            equals="بله",
            required=True,
            maximum=2,
            children=[
                dict(key="start", type="date", label="شروع"),
                dict(key="end", type="date", label="پایان", after="start"),
            ],
        ),
    ]
    assert validate(specs, {"work": "خیر", "jobs": [{"start": "bad"}]}) == {
        "work": "خیر"
    }
    for answers in (
        {"work": "بله"},
        {"work": "بله", "jobs": [{"start": "1405/05/03", "end": "1405/05/01"}]},
    ):
        with pytest.raises(HTTPException):
            validate(specs, answers)
    with pytest.raises(HTTPException):
        jalali("1405/07/31")


def test_required_upload_cannot_be_supplied_as_a_string():
    with pytest.raises(HTTPException):
        validate(
            [dict(key="cv", type="pdf", label="رزومه", required=True)],
            {"cv": "existing.pdf"},
        )


def test_unknown_answers_and_dangling_conditions_rejected():
    with pytest.raises(HTTPException):
        validate([], {"_files": {}})
    with pytest.raises(HTTPException):
        validate(
            [dict(key="city", type="text", label="شهر", when="gone", equals="بله")], {}
        )


def test_faipco_template_can_publish():
    import json
    from pathlib import Path

    template = (
        Path(__file__).resolve().parents[2]
        / "frontend/src/pages/careers/faipco-template.json"
    )
    check_fields(Definition.model_validate(json.loads(template.read_text())).fields)


def test_publish_reports_group_and_dependent_question():
    group = Question(key="work", type="group", label="سوابق", children=[
        Question(key="active", type="yesno", label="شاغل هستید؟"),
        Question(key="office", type="text", label="محل کار", when="active", equals=""),
    ])
    with pytest.raises(HTTPException) as error:
        check_fields([group])
    detail = error.value.detail
    assert tuple(detail["path"]) == (0, 1)
    assert all(s in detail["message"] for s in ("سوابق", "محل کار", "شاغل هستید؟"))


@pytest.mark.parametrize("old_type", ["digits", "number", "text", "national_id"])
def test_national_id_preserves_zeroes_without_mobile_role(old_type):
    field = Question(key="identifier", label="شماره ملی", type=old_type, role="mobile", minimum=11)
    roles = {}
    for value in ("0123456789", "۰۰۱۲۳۴۵۶۷۸", "٠٠٠١٢٣٤٥٦٧"):
        saved = validate_answers([field], {"identifier": value}, roles, {}, "1")
        assert saved["identifier"] == "".join(str(int(c)) for c in value)
    assert roles == {}
    for invalid_value in ("123456789", "09123456789", "001234567a", 1234567890):
        with pytest.raises(HTTPException, match="۱۰ رقم"):
            validate_answers([field], {"identifier": invalid_value}, {}, {}, "1")


@pytest.mark.parametrize("raw,keep,expected", [
    ("۰۰١۲۳", True, "00123"), ("۰۰١۲۳", False, "123"),
    ("-۰۰۰٫۵۰", False, "-0.50"), ("000", False, "0"),
    ("000", True, "000"), ("-۰۲٫۴۰", True, "-02.40"),
    ("001234567890123456", True, "001234567890123456"),
])
def test_number_digits_and_storage(raw, keep, expected):
    n = len(expected.lstrip("-").replace(".", ""))
    field = dict(key="code", label="شناسه", type="number", decimals=2,
                 keep_leading_zeros=keep, min_digits=n, max_digits=n)
    assert validate([field], {"code": raw}) == {"code": expected}
    assert validate([field], {"code": ""}) == {}
    with pytest.raises(HTTPException):
        validate([{**field, "max_digits": None, "min_digits": n+1}], {"code": raw})


def test_number_length_separate_from_range_and_legacy():
    field = dict(key="code", label="کد", type="number", minimum=10, maximum=30)
    assert validate([field], {"code": "0012"})["code"] == "0012"
    field.update(min_digits=4, max_digits=4, keep_leading_zeros=True)
    for bad in ["0009", "0031", "00012", "012", "001x"]:
        with pytest.raises(HTTPException):
            validate([field], {"code": bad})
    with pytest.raises(HTTPException):
        validate([{**field, "keep_leading_zeros": False}], {"code": "0012"})
    for options in [dict(min_digits=5), dict(max_digits=19)]:
        with pytest.raises(HTTPException):
            validate([{**field, **options}], {})


def test_repeated_number_digits():
    group = dict(key="jobs", label="کار", type="group", children=[
        dict(key="code", label="کد", type="number", max_digits=3, keep_leading_zeros=True)])
    assert validate([group], {"jobs": [{"code": "۰۱۲"}]}) == {"jobs": [{"code": "012"}]}
    with pytest.raises(HTTPException):
        validate([group], {"jobs": [{"code": "0012"}]})
