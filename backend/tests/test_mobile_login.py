"""قالب ورودی و اتصال کد ورود به شماره و پروندهٔ درست."""
import pytest
from pydantic import ValidationError

from app.api.v1.endpoints.auth import MobileLoginRequest, MobileLoginVerify
from app.services.mobile_login_service import digest


def test_sms_login_accepts_local_digits():
    request = MobileLoginVerify(mobile="۰۹۱۲۱۲۳۴۵۶۷", code="٠١٢٣٤٥")
    assert request.mobile == "09121234567"
    assert request.code == "012345"


@pytest.mark.parametrize("mobile", ["", "123", "02112345678", "091212345678"])
def test_sms_login_rejects_invalid_numbers(mobile):
    with pytest.raises(ValidationError):
        MobileLoginRequest(mobile=mobile)


def test_sms_login_code_belongs_to_employee_and_mobile():
    value = digest(10, "09121234567", "123456")
    assert value != digest(11, "09121234567", "123456")
    assert value != digest(10, "09121234568", "123456")
    assert value != digest(10, "09121234567", "123457")
