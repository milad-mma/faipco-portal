"""One-use, installation-signed restoration of an existing employee session."""
import base64
import hashlib
import hmac
from datetime import datetime, timezone

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import select

from app.core.security import token_pair
from app.core.ip_allowlist import is_ip_allowlist_enforced, is_ip_allowed
from app.models.employee import Employee
from app.models.mobile_device import MobileDevice
from app.models.user import User
from app.models.user_session import UserSession


def _decode(value):
    return base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)


def _key(value):
    key = serialization.load_der_public_key(_decode(value))
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise ValueError("Invalid installation key")
    return key


def enrollment_key(payload, pairing):
    from app.services.mobile_app_service import _link_hash
    key = getattr(payload, "recovery_key", None)
    attempt = getattr(payload, "recovery_attempt", None)
    if not key or not attempt or not pairing.session_sid or pairing.code_hash != _link_hash(payload.code):
        return None
    digest = hashlib.sha256(f"faipco-link-v1|{attempt}|{key}".encode()).digest()
    if not hmac.compare_digest(base64.urlsafe_b64encode(digest).rstrip(b"="), payload.code.encode()):
        return None
    try:
        _key(key)
    except (ValueError, UnsupportedAlgorithm):
        return None
    return key


async def recover(db, payload, client_ip):
    from app.services.mobile_app_service import active_device_session
    raw_id, timestamp, signature = payload.proof.split(".")
    now = datetime.now(timezone.utc)
    if not -15000 <= now.timestamp() * 1000 - int(timestamp) <= 90000:
        return None
    if int(raw_id) > 2147483647:
        return None
    device = await db.scalar(select(MobileDevice).where(
        MobileDevice.id == int(raw_id), MobileDevice.device_uid == payload.installation,
        MobileDevice.revoked_at.is_(None), MobileDevice.recovery_key.is_not(None),
        MobileDevice.session_sid.is_not(None), MobileDevice.employee_id.is_not(None),
    ).with_for_update().execution_options(populate_existing=True))
    if device is None:
        return None
    message = f"faipco-recover-v1|{raw_id}|{device.device_uid}|{payload.link}|{timestamp}|{device.token_hash}"
    try:
        _key(device.recovery_key).verify(_decode(signature), message.encode(), ec.ECDSA(hashes.SHA256()))
    except (InvalidSignature, ValueError, UnsupportedAlgorithm):
        return None
    if await is_ip_allowlist_enforced(db) and not await is_ip_allowed(db, client_ip):
        return None
    sid = device.session_sid
    session_id = await active_device_session(db, device)
    if not session_id:
        return None
    session = await db.scalar(select(UserSession).join(User, User.id == UserSession.user_id)
        .join(Employee, Employee.id == User.employee_id).where(
            UserSession.id == session_id, UserSession.revoked_at.is_(None),
            User.is_active.is_(True), User.is_superuser.is_(False),
            Employee.id == device.employee_id, Employee.is_active.is_(True), Employee.is_enabled.is_(True),
            (User.password_changed_at.is_(None) | (User.password_changed_at <= UserSession.created_at)),
        ).with_for_update(of=UserSession))
    if session is None:
        return None
    # Consume atomically. Next automatic registration rotates the device token
    # before re-arming this key, so earlier signatures cannot become valid again.
    device.recovery_key = None
    pair = token_pair(str(device.user_id), sid)
    await db.commit()
    return pair
