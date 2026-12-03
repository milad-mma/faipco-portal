"""ورود پیامکی با شمارهٔ یکتای یک پرسنل فعال."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging

from sqlalchemy import case, func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import get_settings
from app.core.rate_limit import check_login_lockout
from app.db.session import AsyncSessionLocal
from app.models.employee import Employee
from app.models.rate_limit import LoginAttempt
from app.models.user import User
from app.models.verification_code import mobile_login_codes as codes
from app.services.auth_service import AuthService
from app.services.otp_service import CODE_TTL_SECONDS, MAX_ATTEMPTS, RESEND_COOLDOWN_SECONDS, generate_code
from app.services.sms_service import SmsNotConfiguredError, send_sms_code

logger = logging.getLogger(__name__)


async def take_request_slot(db, ip, action, limit):
    """سقف مشترک تمام workerها برای درخواست‌های یک IP در دقیقه."""
    now = datetime.now(timezone.utc)
    start = now.replace(second=0, microsecond=0)
    table = LoginAttempt.__table__
    expired = table.c.updated_at < start
    stmt = insert(table).values(identifier=f"sms-login:{action}:{ip}", fail_count=1,
                                locked_until=None, updated_at=now)
    stmt = stmt.on_conflict_do_update(
        index_elements=[table.c.identifier],
        set_={"fail_count": case((expired, 1), else_=table.c.fail_count + 1),
              "updated_at": now},
        where=expired | (table.c.fail_count < limit),
    ).returning(table.c.id)
    allowed = (await db.scalar(stmt)) is not None
    await db.commit()
    return allowed


async def recipient(db, mobile):
    """بررسی قالب‌های قدیمی شماره و یکتایی بین همهٔ سایت‌ها، حتی برای اولین ورود."""
    digits = func.regexp_replace(func.translate(Employee.mobile, "۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩",
                                                "01234567890123456789"), "[^0-9]", "", "g")
    local = mobile[1:]
    employees = (await db.scalars(select(Employee).where(
        Employee.is_active, Employee.is_enabled, digits.in_([mobile, local, "98"+local, "0098"+local])
    ).order_by(Employee.id).limit(2).with_for_update())).all()
    if len(employees) != 1:
        return None
    employee = employees[0]
    users = (await db.scalars(select(User).where(User.employee_id == employee.id)
                              .limit(2).with_for_update())).all()
    if len(users) > 1 or (users and not users[0].is_active):
        return None
    for identifier in {employee.personnel_code, *(user.username for user in users)}:
        if await check_login_lockout(db, identifier) is not None:
            return None
    return employee, users[0] if users else None


def digest(employee_id, mobile, code):
    data = f"mobile-login:{employee_id}:{mobile}:{code}".encode()
    return hmac.new(get_settings().SECRET_KEY.encode(), data, hashlib.sha256).hexdigest()


async def send_code(mobile):
    """ارسال پس از پاسخ عمومی؛ خطای درگاه و وجود حساب از طریق پاسخ مشخص نمی‌شود."""
    async with AsyncSessionLocal() as db:
        match = await recipient(db, mobile)
        if not match:
            return
        employee, _ = match
        now = datetime.now(timezone.utc)
        code = generate_code()
        values = dict(digest=digest(employee.id, mobile, code), issued_at=now, attempts_left=MAX_ATTEMPTS)
        stmt = insert(codes).values(employee_id=employee.id, **values).on_conflict_do_update(
            index_elements=[codes.c.employee_id], set_=values,
            where=codes.c.issued_at <= now - timedelta(seconds=RESEND_COOLDOWN_SECONDS),
        ).returning(codes.c.employee_id)
        issued = await db.scalar(stmt)
        await db.commit()
        if issued is not None:
            try:
                await send_sms_code(db, to_mobile=mobile, code=code, login=True)
            except SmsNotConfiguredError as exc:
                logger.error("ارسال کد ورود انجام نشد: %s", exc)
            except Exception:
                logger.warning("ارسال پیامک ورود از درگاه ناموفق بود")


async def verify_code(db, mobile, code, ip, agent, client_app):
    """مصرف اتمیک کد و صدور نشست پس از بررسی دوبارهٔ مالکیت شماره و فعال بودن حساب."""
    match = await recipient(db, mobile)
    if not match:
        return None
    employee, user = match
    row = (await db.execute(select(codes).where(
        codes.c.employee_id == employee.id, codes.c.attempts_left > 0,
        codes.c.issued_at > datetime.now(timezone.utc) - timedelta(seconds=CODE_TTL_SECONDS),
    ).with_for_update())).mappings().one_or_none()
    if not row:
        return None
    valid = hmac.compare_digest(row.digest, digest(employee.id, mobile, code))
    await db.execute(codes.update().where(codes.c.employee_id == employee.id).values(
        attempts_left=0 if valid else row.attempts_left - 1))
    if not valid:
        await db.commit()
        return None
    service = AuthService(db)
    if user is None:
        user = await service.repo.get_or_create_employee_user(employee, commit=False)
    return await service.issue_login_session(user, ip, agent, client_app)
