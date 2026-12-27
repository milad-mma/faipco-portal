"""
Endpointهای احراز هویت (Authentication).
- login: فرم ورود یکپارچه برای کاربران مدیریت و پرسنل؛ refresh: تمدید توکن.
- me / me/password / me/contact-info: اطلاعات، رمز عبور و اطلاعات تماس کاربر جاری.
- me/password/otp-options، me/password/otp، me/mobile/otp، me/email/otp: کد تأیید یک‌بارمصرف برای تغییر رمز و موبایل و ایمیل.
- forgot-password / verify-reset-code / reset-password: جریان بازنشانی رمز عبور با ایمیل یا پیامک.
"""
from pydantic import BaseModel, Field
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import func, select

from app.core.config import get_settings
from app.core.deps import get_current_user, oauth2_scheme
from app.core.ip_allowlist import get_client_ip
from app.core.rate_limit import check_login_lockout, record_failed_login, reset_login_attempts
from app.services import login_security_service as login_security
from app.db.session import get_db
from app.models.employee import Employee
from app.models.user import User
from app.schemas.auth import (
    ChangePasswordRequest,
    ContactInfoUpdateRequest,
    EmailOtpRequest,
    ForgotPasswordRequest,
    LoginRequest,
    MobileOtpRequest,
    PasswordOtpRequest,
    RefreshRequest,
    ResetPasswordRequest,
    TokenResponse,
    VerifyResetCodeRequest,
)
from app.schemas.user import UserOut
from app.services.menu_counts import pending_menu_counts
from app.services import session_service
from app.services.auth_service import AuthError, AuthIpBlockedError, AuthLockedError, AuthService
from app.services.employee_contact_service import ContactInfoUpdateError, normalize_mobile, update_my_contact_info
from app.core.security import check_password_strength, decode_token
from app.services import mobile_login_service, otp_service
from app.core.text_normalize import normalize_search_text
from pydantic import field_validator
from app.services.password_reset_service import (
    PasswordResetError,
    is_short_code,
    request_reset,
    reset_password,
    verify_reset_token,
)

router = APIRouter()


@router.get("/me/menu-counts", response_model=dict[str, int])
async def get_menu_counts(db: AsyncSession = Depends(get_db), user: User = Depends(get_current_user)):
    """تعداد کارهای منتظر اقدام در منوی همین کاربر."""
    return await pending_menu_counts(db, user)


@router.post("/login", response_model=TokenResponse)
async def login(payload: LoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """
    ورود یکپارچه: username/password برای مدیریت (یوزرنیم + رمز) و پرسنل (کد پرسنلی + کد ملی)؛ تشخیص در AuthService.login().
    دسترسی: عمومی. خروجی: access و refresh token.
    خطاها: 403 (IP مجاز نیست)، 429 (قفل موقت شناسه یا مسدودیت IP، با هدر Retry-After)، 401 (اطلاعات نادرست
    یا کپچای لازم/اشتباه). بدنه‌ی 401 فیلد captcha_required دارد: True یعنی تلاش بعدی باید با captcha_id و
    captcha_answer (از GET /auth/captcha) فرستاده شود.
    """
    service = AuthService(db)
    try:
        access_token, refresh_token = await service.login(
            payload.username,
            payload.password,
            client_ip=get_client_ip(request),
            captcha_id=payload.captcha_id,
            captcha_answer=payload.captcha_answer,
            user_agent=request.headers.get("user-agent"),
            client_app=(request.headers.get("x-client-app") or "").strip().lower()[:20] or None,
        )
    except AuthIpBlockedError as e:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except AuthLockedError as e:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(e),
            headers={"Retry-After": str(e.retry_after_seconds)},
        )
    except AuthError as e:
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": str(e), "captcha_required": bool(getattr(e, "captcha_required", False))},
        )
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


class MobileLoginRequest(BaseModel):
    mobile: str = Field(pattern=r"^09[0-9]{9}$")
    captcha_id: str | None = Field(default=None, max_length=36)
    captcha_answer: str | None = Field(default=None, max_length=20)

    @field_validator("mobile", mode="before")
    @classmethod
    def normalize_number(cls, value):
        return normalize_search_text(value)


class MobileLoginVerify(MobileLoginRequest):
    code: str = Field(pattern=r"^[0-9]{6}$")

    @field_validator("code", mode="before")
    @classmethod
    def normalize_digits(cls, value):
        return normalize_search_text(value)


async def mobile_login_access(payload, request, db, action, limit):
    ip = get_client_ip(request)
    agent = request.headers.get("user-agent")
    try:
        cfg = await AuthService(db).check_login_access(
            payload.mobile, ip, payload.captcha_id, payload.captcha_answer, agent)
    except AuthIpBlockedError as exc:
        raise HTTPException(403, str(exc)) from exc
    except AuthLockedError as exc:
        raise HTTPException(429, str(exc), headers={"Retry-After": str(exc.retry_after_seconds)}) from exc
    except AuthError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc), "captcha_required": True})
    if not await mobile_login_service.take_request_slot(db, ip, action, limit):
        raise HTTPException(429, "تعداد درخواست‌ها زیاد است. یک دقیقه دیگر دوباره تلاش کنید.")
    return cfg


@router.post("/login/mobile/request", status_code=202)
async def request_mobile_login(payload: MobileLoginRequest, request: Request, background: BackgroundTasks,
                               db: AsyncSession = Depends(get_db)):
    access = await mobile_login_access(payload, request, db, "send", 30)
    if isinstance(access, JSONResponse):
        return access
    background.add_task(mobile_login_service.send_code, payload.mobile)
    return {"resend_after": otp_service.RESEND_COOLDOWN_SECONDS}


@router.post("/login/mobile/verify", response_model=TokenResponse)
async def verify_mobile_login(payload: MobileLoginVerify, request: Request, db: AsyncSession = Depends(get_db)):
    cfg = await mobile_login_access(payload, request, db, "verify", 60)
    if isinstance(cfg, JSONResponse):
        return cfg
    ip = get_client_ip(request)
    agent = request.headers.get("user-agent")
    tokens = await mobile_login_service.verify_code(
        db, payload.mobile, payload.code, ip, agent,
        (request.headers.get("x-client-app") or "").strip().lower()[:20] or None)
    if tokens is None:
        await login_security.record_login_failure(db, cfg, payload.mobile, ip or "unknown", agent)
        required = await login_security.captcha_required_for_login(db, cfg, payload.mobile, ip or "unknown")
        return JSONResponse(status_code=400, content={
            "detail": "کد ورود اشتباه یا منقضی شده است.", "captcha_required": required})
    await reset_login_attempts(db, payload.mobile)
    return TokenResponse(access_token=tokens[0], refresh_token=tokens[1])


@router.get("/captcha-status")
async def captcha_status(
    request: Request,
    identifier: str | None = Query(default=None, max_length=255),
    db: AsyncSession = Depends(get_db),
):
    """
    آیا ورود بعدی کپچا لازم دارد؟ (بر اساس IP درخواست و، اگر داده شود، شناسه). دسترسی: عمومی.
    فرانت هنگام باز شدن صفحه‌ی ورود و بعد از وارد کردن شناسه صدا می‌زند تا بعد از رفرش هم کپچا از
    همان ابتدا نمایش داده شود. خروجی: {required}. چیزی درباره‌ی وجود حساب برنمی‌گرداند.
    """
    cfg = await login_security.get_login_security_settings(db)
    required = await login_security.captcha_required_for_login(db, cfg, (identifier or "").strip(), get_client_ip(request))
    return {"required": required}


@router.get("/captcha")
async def get_captcha(purpose: str = Query(default="login", pattern="^(login|forgot)$"), db: AsyncSession = Depends(get_db)):
    """
    کپچای تصویری داخلی. دسترسی: عمومی. خروجی: {required, captcha_id, image (data URL PNG), expires_in}.
    purpose=forgot: اگر کپچای فراموشی رمز خاموش باشد فقط {required: false} برمی‌گردد.
    purpose=login: همیشه چالش می‌سازد (فرانت فقط بعد از پاسخ captcha_required آن را صدا می‌زند).
    """
    cfg = await login_security.get_login_security_settings(db)
    if purpose == "forgot" and not (cfg.captcha_enabled and cfg.captcha_on_forgot_password):
        return {"required": False}
    return {"required": True, **(await login_security.create_captcha(db))}


@router.post("/refresh", response_model=TokenResponse)
async def refresh_token(payload: RefreshRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """
    با refresh token معتبر، جفت توکن جدید (access + refresh) صادر می‌کند.
    دسترسی: عمومی (نیازمند refresh token). خطا: 401 اگر توکن نامعتبر یا منقضی باشد.
    """
    service = AuthService(db)
    try:
        access_token, new_refresh_token = await service.refresh(
            payload.refresh_token,
            client_ip=get_client_ip(request),
            user_agent=request.headers.get("user-agent"),
            client_app=(request.headers.get("x-client-app") or "").strip().lower()[:20] or None,
        )
    except AuthError as e:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(e))
    return TokenResponse(access_token=access_token, refresh_token=new_refresh_token)


@router.get("/me", response_model=UserOut)
async def read_current_user(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """اطلاعات کامل کاربر جاری (UserOut) را برمی‌گرداند. دسترسی: هر کاربر واردشده."""
    return await AuthService(db).get_me(current_user)


def _otp_http_error(e: otp_service.OtpError) -> HTTPException:
    """OtpError → 429 (ارسال زودهنگام، با Retry-After) یا 400. هرگز 401 تا interceptor فرانت نشست را نبندد."""
    if e.retry_after:
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(e),
            headers={"Retry-After": str(e.retry_after)},
        )
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))


@router.get("/me/password/otp-options")
async def password_otp_options(current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """
    روش تأیید هویت برای تغییر رمز کاربر جاری. دسترسی: هر کاربر واردشده.
    خروجی: {otp_required, channels: {"sms"?: موبایل ماسک‌شده, "email"?: ایمیل ماسک‌شده}, sms_enabled,
    code_ttl_seconds, resend_cooldown_seconds}. otp_required=false یعنی کانالی نیست و «رمز عبور فعلی» لازم است.
    sms_enabled برای دیالوگ مشخصات: روشن = تغییر موبایل با کد پیامکی، خاموش = با رمز فعلی.
    """
    options = await otp_service.password_options(db, current_user)
    return {
        "otp_required": options.otp_required,
        "sms_enabled": await otp_service.sms_available(db),
        "channels": options.channels,
        "code_ttl_seconds": otp_service.CODE_TTL_SECONDS,
        "resend_cooldown_seconds": otp_service.RESEND_COOLDOWN_SECONDS,
    }


@router.post("/me/password/otp")
async def send_password_otp(
    payload: PasswordOtpRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    کد تأیید تغییر رمز را با پیامک (به موبایل کاربر) یا ایمیل (به ایمیل کاربر) می‌فرستد. دسترسی: هر کاربر واردشده.
    خروجی: {masked_contact, expires_in_seconds, resend_cooldown_seconds}.
    خطا: 400 (کانال در دسترس نیست / ارسال ناموفق)، 429 (ارسال دوباره زودتر از ۶۰ ثانیه).
    """
    options = await otp_service.password_options(db, current_user)
    if payload.channel not in options.channels:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="این روش ارسال کد برای شما در دسترس نیست.")
    if payload.channel == "sms":
        destination = await otp_service.user_mobile(db, current_user)
    else:
        destination = await otp_service.user_email(db, current_user)
    try:
        ttl = await otp_service.request_code(
            db, current_user, purpose=otp_service.PURPOSE_PASSWORD, channel=payload.channel, destination=destination
        )
    except otp_service.OtpError as e:
        raise _otp_http_error(e)
    return {
        "masked_contact": options.channels[payload.channel],
        "expires_in_seconds": ttl,
        "resend_cooldown_seconds": otp_service.RESEND_COOLDOWN_SECONDS,
    }


@router.put("/me/password", response_model=TokenResponse)
async def change_password(
    payload: ChangePasswordRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    رمز عبور کاربر جاری را تغییر می‌دهد. تأیید هویت: اگر کاربر موبایل/ایمیل قابل‌استفاده دارد، otp_code (از
    POST /auth/me/password/otp)، وگرنه current_password. چون تغییر رمز همه‌ی توکن‌های قبلی را باطل می‌کند،
    جفت توکن تازه برمی‌گرداند تا نشست جاری بدون ورود مجدد ادامه یابد (کلاینت در client.js ذخیره می‌کند).
    دسترسی: هر کاربر واردشده. خطا: 400 اگر کد/رمز فعلی نادرست یا رمز جدید نامعتبر باشد.
    """
    service = AuthService(db)
    options = await otp_service.password_options(db, current_user)
    try:
        if options.otp_required:
            # قدرت رمز پیش از مصرف کد بررسی می‌شود تا با رمز ضعیف، کد هدر نرود
            weak = check_password_strength(payload.new_password)
            if weak:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=weak)
            try:
                await otp_service.verify_and_consume(
                    db, current_user, purpose=otp_service.PURPOSE_PASSWORD, code=payload.otp_code
                )
            except otp_service.OtpError as e:
                raise _otp_http_error(e)
            access_token, refresh_token = await service.change_password(
                current_user, None, payload.new_password, verified=True, sid=_sid(request)
            )
        else:
            if not payload.current_password:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="رمز عبور فعلی را وارد کنید.")
            access_token, refresh_token = await service.change_password(
                current_user, payload.current_password, payload.new_password, sid=_sid(request)
            )
    except AuthError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/me/mobile/otp")
async def send_mobile_otp(
    payload: MobileOtpRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    کد تأیید تغییر موبایل را با پیامک به «شماره‌ی جدید» می‌فرستد. دسترسی: هر کاربر واردشده.
    خروجی: {masked_contact, expires_in_seconds, resend_cooldown_seconds}.
    خطا: 400 (شماره نامعتبر/تکراری، سرویس پیامک خاموش، ارسال ناموفق)، 429 (ارسال دوباره زودتر از ۶۰ ثانیه).
    """
    if current_user.employee_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="این حساب به هیچ پرسنلی متصل نیست، پس موبایل قابل‌ذخیره نیست",
        )
    try:
        new_mobile = normalize_mobile(normalize_search_text(payload.mobile))
    except ContactInfoUpdateError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    if new_mobile == (await otp_service.user_mobile(db, current_user) or ""):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="این شماره همان شماره‌ی فعلی شماست.")
    if not await otp_service.sms_available(db):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="سرویس پیامک فعال نیست.")
    try:
        ttl = await otp_service.request_code(
            db, current_user, purpose=otp_service.PURPOSE_MOBILE, channel="sms", destination=new_mobile
        )
    except otp_service.OtpError as e:
        raise _otp_http_error(e)
    return {
        "masked_contact": otp_service.mask_mobile(new_mobile),
        "expires_in_seconds": ttl,
        "resend_cooldown_seconds": otp_service.RESEND_COOLDOWN_SECONDS,
    }


class LogoutRequest(BaseModel):
    refresh_token: str | None = Field(default=None, max_length=4000)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    payload: LogoutRequest | None = None,
    db: AsyncSession = Depends(get_db),
    token: str | None = Depends(oauth2_scheme),
):
    """
    خروج از همین دستگاه: فقط نشست جاری باطل می‌شود؛ دستگاه‌های دیگر کاربر وارد می‌مانند (Migration 115).
    نشست از sid توکن دسترسی یا (اگر منقضی شده) از رفرش‌توکن داخل بدنه پیدا می‌شود؛ داشتن رفرش‌توکن خودش مالکیت نشست
    را ثابت می‌کند. همیشه 204 (بدون افشای وضعیت). کلاینت پس از آن توکن‌های محلی را پاک می‌کند.
    """
    sid = None
    for raw in (token, payload.refresh_token if payload else None):
        data = decode_token(raw) if raw else None
        if data and data.get("sid"):
            sid = data["sid"]
            break
    await session_service.revoke_by_sid(db, sid, reason="logout")
    await db.commit()


# ---------- دستگاه‌های من (نشست‌ها) ----------


def _sid(request: Request) -> str | None:
    """sid نشست جاری که get_current_user روی request گذاشته است."""
    return getattr(request.state, "session_sid", None)


@router.get("/me/sessions")
async def my_sessions(
    request: Request, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    """دستگاه‌های فعال من (برچسب دستگاه/مرورگر، IP، آخرین فعالیت) با علامت نشست جاری + سقف مؤثر."""
    sessions = await session_service.active_sessions(db, current_user.id)
    from app.models.push_subscription import PushSubscription
    active_counts = dict((await db.execute(
        select(PushSubscription.session_id, func.count(PushSubscription.id))
        .where(PushSubscription.user_id == current_user.id, PushSubscription.session_id.is_not(None))
        .group_by(PushSubscription.session_id)
    )).all())
    items = []
    for session in sessions:
        row = session_service.to_dict(session, current_sid=_sid(request))
        row["push_subscriptions"] = active_counts.get(session.id, 0)
        items.append(row)
    return {
        "items": items,
        "max_sessions": await session_service.effective_limit(db, current_user),
    }


@router.delete("/me/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_my_session(
    session_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """خروج از راه دور یکی از دستگاه‌های دیگرم (نشست جاری با این مسیر باطل نمی‌شود؛ برای آن /logout)."""
    sessions = await session_service.active_sessions(db, current_user.id)
    target = next((s for s in sessions if s.id == session_id), None)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="دستگاه پیدا نشد یا قبلاً خارج شده است")
    if target.sid == _sid(request):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="برای خروج از همین دستگاه از «خروج از حساب» استفاده کنید")
    await session_service.revoke(db, session_id, user_id=current_user.id, reason="remote")
    await db.commit()


class MySessionLimitIn(BaseModel):
    max_sessions: int = Field(ge=1, le=3)


@router.put("/me/sessions/limit")
async def set_my_session_limit(
    payload: MySessionLimitIn, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    """هر کاربر سقف دستگاه‌های هم‌زمان خودش را (۱ تا ۳) تعیین می‌کند؛ از ورود بعدی اعمال می‌شود، کسی همین حالا خارج نمی‌شود."""
    current_user.max_sessions = payload.max_sessions
    await db.commit()
    return {"max_sessions": current_user.max_sessions}


@router.post("/me/sessions/revoke-others", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_other_sessions(
    request: Request, current_user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    """خروج از همه‌ی دستگاه‌های دیگر به‌جز همین دستگاه."""
    await session_service.revoke_all(db, current_user.id, reason="remote", except_sid=_sid(request))
    await db.commit()


async def _email_sms_target(db, employee, user, email):
    if not employee or not employee.mobile:
        raise HTTPException(400, "برای تأیید ایمیل ابتدا یک شمارهٔ موبایل ثبت کنید.")
    if (employee.email or user.email or "").strip().casefold() == email.casefold():
        raise HTTPException(400, "این ایمیل قبلاً ثبت شده است.")
    try:
        mobile = normalize_mobile(normalize_search_text(employee.mobile))
    except ContactInfoUpdateError:
        raise HTTPException(400, "شمارهٔ ثبت‌شده معتبر نیست. ابتدا شمارهٔ موبایل را اصلاح کنید.")
    if not await otp_service.sms_available(db):
        raise HTTPException(400, "سرویس پیامک فعال نیست. ثبت ایمیل به تأیید پیامکی نیاز دارد.")
    return mobile


@router.post("/me/email/otp")
async def send_email_change_sms(
    payload: EmailOtpRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Confirm this email change by SMS. Never take the SMS destination from the client."""
    employee = await db.get(Employee, current_user.employee_id) if current_user.employee_id else None
    target = await _email_sms_target(db, employee, current_user, payload.email)
    try:
        ttl = await otp_service.request_code(
            db, current_user, purpose=otp_service.PURPOSE_EMAIL, channel="sms",
            destination=target, email=payload.email,
        )
    except otp_service.OtpError as err:
        raise _otp_http_error(err)
    return {"masked_contact": otp_service.mask_mobile(target), "expires_in_seconds": ttl,
            "resend_cooldown_seconds": otp_service.RESEND_COOLDOWN_SECONDS}


@router.put("/me/contact-info")
async def update_my_contact_info_endpoint(
    payload: ContactInfoUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Save only the confirmed field, including when a legacy form submits both."""
    employee = None
    if current_user.employee_id is not None:
        employee = await db.get(Employee, current_user.employee_id, with_for_update=True, populate_existing=True)
    stored = (employee.mobile if employee else None) or ""
    previous_email = (employee.email if employee else None) or current_user.email or ""
    email = payload.email if payload.email and payload.email.casefold() != previous_email.strip().casefold() else None
    try:
        new_mobile = normalize_mobile(normalize_search_text(payload.mobile)) if payload.mobile is not None else None
    except ContactInfoUpdateError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if new_mobile == "".join(c for c in normalize_search_text(stored) if c.isdigit()):
        new_mobile = None
    if email and new_mobile:
        raise HTTPException(400, "شماره موبایل و ایمیل را جداگانه تغییر دهید.")
    if not email and not new_mobile:
        raise HTTPException(400, "تغییری برای ذخیره وجود ندارد.")

    if email:
        target = await _email_sms_target(db, employee, current_user, email)
        try:
            await otp_service.verify_and_consume(
                db, current_user, purpose=otp_service.PURPOSE_EMAIL,
                code=payload.email_otp_code, destination=target, email=email,
            )
        except otp_service.OtpError as err:
            raise _otp_http_error(err)
    elif new_mobile:
        if await otp_service.sms_available(db):
            # کد پیامک‌شده به همان شماره‌ی جدید (ثابت می‌کند شماره در دست کاربر است)
            try:
                await otp_service.verify_and_consume(
                    db, current_user, purpose=otp_service.PURPOSE_MOBILE,
                    code=payload.mobile_otp_code, destination=new_mobile,
                )
            except otp_service.OtpError as e:
                raise _otp_http_error(e)
        else:
            # سرویس پیامک خاموش است: مثل قبل با رمز فعلی
            if not payload.current_password:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="برای تغییر موبایل، رمز عبور فعلی خود را وارد کنید.",
                )
            try:
                await AuthService(db).verify_current_credential(current_user, payload.current_password)
            except AuthError as e:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    try:
        result = await update_my_contact_info(db, current_user, email=email, mobile=new_mobile)
    except ContactInfoUpdateError as e:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))
    return result


@router.post("/forgot-password")
async def forgot_password(
    payload: ForgotPasswordRequest, request: Request, db: AsyncSession = Depends(get_db)
):
    """
    درخواست بازنشانی رمز: لینک (ایمیل) یا کد ۶ رقمی (پیامک) می‌فرستد. دسترسی: عمومی.
    همیشه masked_contact و expires_in_seconds (عمر کامل کانال) برمی‌گرداند، حتی برای شناسه‌ی نامعتبر
    (ماسک ساختگی)، تا وجود حساب قابل تشخیص نباشد. ارسال واقعی در پس‌زمینه است؛ خطای درگاه فقط لاگ می‌شود.
    خطا: 429 اگر IP مسدود باشد یا سقف درخواست‌های فراموشی رمز از این IP در بازه پر شده باشد.
    """
    client_ip = get_client_ip(request)
    user_agent = request.headers.get("user-agent")
    cfg = await login_security.get_login_security_settings(db)
    # مسدودیت IP همین‌جا هم اعمال می‌شود (جلوی ارسال انبوه پیامک/ایمیل از یک IP)
    ip_remaining = await login_security.ip_block_remaining(db, cfg, client_ip)
    if ip_remaining is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"به‌خاطر تلاش‌های ناموفق زیاد از این شبکه، درخواست موقتاً مسدود شده — {int(ip_remaining) // 60 + 1} دقیقه دیگر امتحان کنید.",
        )
    # سقف جدای درخواست‌های فراموشی رمز از یک IP (ضد بررسی انبوه شناسه‌ها و پیامک انبوه)
    if await login_security.forgot_password_ip_exceeded(db, cfg, client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"تعداد درخواست‌های بازیابی رمز از این شبکه زیاد است — {cfg.ip_window_minutes} دقیقه دیگر امتحان کنید.",
        )
    if cfg.captcha_enabled and cfg.captcha_on_forgot_password:
        if not payload.captcha_id or not payload.captcha_answer:
            return JSONResponse(status_code=400, content={"detail": "لطفاً کد امنیتی تصویر را وارد کنید.", "captcha_required": True})
        if not await login_security.verify_captcha(db, payload.captcha_id, payload.captcha_answer):
            await login_security.record_other_failure(db, cfg, "captcha_failed", client_ip, payload.identifier, user_agent)
            return JSONResponse(
                status_code=400,
                content={"detail": "کد امنیتی اشتباه یا منقضی است؛ کد جدید را وارد کنید.", "captcha_required": True},
            )
    await login_security.log_event(db, "forgot_password", client_ip, payload.identifier, user_agent)

    settings = get_settings()
    reset_link_base = f"{settings.FRONTEND_URL.rstrip('/')}/reset-password"  # آدرس صفحه‌ی بازنشانی در فرانت‌اند
    # ارسال در پس‌زمینه انجام می‌شود؛ خطای درگاه پیامک/ایمیل به کاربر برنمی‌گردد (نشت وجود حساب و زمان پاسخ)
    result = await request_reset(db, payload.identifier, payload.channel, reset_link_base)

    # masked_contact جدا از متن پیام برگردانده می‌شود تا فرانت‌اند آن را با جهت LTR نمایش دهد
    # (درج اعداد/ایمیل لاتین وسط جمله‌ی فارسی RTL باعث به‌هم‌ریختگی نمایش دوجهته می‌شود)
    if payload.channel == "sms":
        message = "کد تأیید بازنشانی رمز عبور به شماره زیر پیامک شد."
    else:
        message = "لینک بازنشانی رمز عبور به آدرس زیر ارسال شد. لطفاً صندوق ایمیل خود را بررسی کنید."

    return {
        "message": message,
        "masked_contact": result.masked_contact,
        "expires_in_seconds": result.expires_in_seconds,
    }


def _require_identifier_for_short_code(token: str, identifier: str | None) -> None:
    """کد ۶ رقمی پیامکی بدون شناسه‌ی حساب پذیرفته نمی‌شود (400)؛ توکن طولانی لینک ایمیل به شناسه نیاز ندارد."""
    if is_short_code(token) and not (identifier or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="برای تأیید کد پیامکی، شناسه‌ی ورود (کد پرسنلی/نام کاربری) هم لازم است؛ درخواست را از ابتدا تکرار کنید.",
        )


@router.post("/verify-reset-code")
async def verify_reset_code_endpoint(
    payload: VerifyResetCodeRequest, request: Request, db: AsyncSession = Depends(get_db)
):
    """
    اعتبار کد/توکن بازنشانی را بدون مصرف آن بررسی می‌کند (در جریان پیامکی، پیش از نمایش فرم رمز جدید).
    برای کد ۶ رقمی پیامکی، identifier (همان شناسه‌ی مرحله‌ی اول) الزامی است و کد به حساب او مقید می‌شود؛
    هر کد اشتباه شمارنده‌ی آن توکن را بالا می‌برد و بعد از چند تلاش توکن باطل می‌شود.
    دسترسی: عمومی، با قفل موقت بر اساس IP در برابر Brute-force.
    خطاها: 429 (قفل موقت)، 400 (کد نامعتبر یا منقضی).
    """
    client_ip = get_client_ip(request)
    lockout_key = f"reset-password:{client_ip}"  # کلید قفل مشترک با reset-password
    # اگر این IP در حال حاضر قفل باشد، درخواست رد می‌شود
    locked_remaining = await check_login_lockout(db, lockout_key)
    if locked_remaining is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"تعداد تلاش‌های ناموفق زیاد بوده است. لطفاً {int(locked_remaining) + 1} ثانیه دیگر تلاش کنید.",
        )
    _require_identifier_for_short_code(payload.token, payload.identifier)

    # بررسی کد؛ در صورت شکست، یک تلاش ناموفق برای این IP ثبت می‌شود
    try:
        await verify_reset_token(db, payload.token, payload.identifier)
    except PasswordResetError as e:
        cfg = await login_security.get_login_security_settings(db)
        await record_failed_login(db, lockout_key, cfg.attempts_per_tier, login_security.lock_seconds(cfg))
        await login_security.record_other_failure(
            db, cfg, "reset_code_failed", client_ip, payload.identifier, request.headers.get("user-agent")
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    await reset_login_attempts(db, lockout_key)  # موفقیت: شمارنده‌ی تلاش‌ها صفر می‌شود
    return {"message": "کد تأیید معتبر است."}


@router.post("/reset-password")
async def reset_password_endpoint(
    payload: ResetPasswordRequest, request: Request, db: AsyncSession = Depends(get_db)
):
    """
    با کد/توکن معتبر، رمز عبور جدید را ثبت می‌کند و توکن را مصرف می‌کند. دسترسی: عمومی.
    قفل موقت بر اساس IP (زیرساخت app/core/rate_limit.py، امن برای چند worker) از حدس کد ۶ رقمی پیامکی جلوگیری می‌کند.
    خطاها: 429 (قفل موقت)، 400 (توکن نامعتبر/منقضی یا رمز نامعتبر).
    """
    client_ip = get_client_ip(request)
    lockout_key = f"reset-password:{client_ip}"
    # اگر این IP در حال حاضر قفل باشد، درخواست رد می‌شود
    locked_remaining = await check_login_lockout(db, lockout_key)
    if locked_remaining is not None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"تعداد تلاش‌های ناموفق زیاد بوده است. لطفاً {int(locked_remaining) + 1} ثانیه دیگر تلاش کنید.",
        )

    _require_identifier_for_short_code(payload.token, payload.identifier)

    # تغییر رمز؛ در صورت شکست، یک تلاش ناموفق برای این IP ثبت می‌شود
    try:
        await reset_password(db, payload.token, payload.new_password, payload.identifier)
    except PasswordResetError as e:
        cfg = await login_security.get_login_security_settings(db)
        await record_failed_login(db, lockout_key, cfg.attempts_per_tier, login_security.lock_seconds(cfg))
        await login_security.record_other_failure(
            db, cfg, "reset_code_failed", client_ip, payload.identifier, request.headers.get("user-agent")
        )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(e))

    await reset_login_attempts(db, lockout_key)
    return {"message": "رمز عبور با موفقیت تغییر کرد. اکنون می‌توانید وارد شوید."}
