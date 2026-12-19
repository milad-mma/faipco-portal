"""Signed delivery-specific capabilities. A retry preserves the first server confirmation."""
import hashlib
import hmac
import logging
from time import time

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.config import get_settings
from app.models.office_automation import OaNotificationOutbox
from app.models.push_dispatch import OfficePushReceipt, PushDispatchDelivery, PushDispatchJob


logger = logging.getLogger("faipco.push.receipts")


class DeliveryNotFound(Exception):
    """Signed receipt has no matching dispatch delivery."""


def signature(value):
    return hmac.new(get_settings().SECRET_KEY.encode(), b"push-receipt-v1:" + value.encode(),
                    hashlib.sha256).hexdigest()


def issue_receipt(key, sub):
    expires = int(time()) + 60 * 86400
    value = f"{expires}.{sub.id}.{sub.session_id}.{sub.user_id}.{key}"
    return f"{signature(value)}.{value}"


async def receipt_identity(db, key, sid, session_id, uid, native=None):
    from app.models.push_dispatch import AndroidNotification as Inbox
    from app.models.user_session import UserSession
    from app.services.session_service import device_label
    if native is not None:
        return "native", " ".join(str(x) for x in ("اندروید", native.manufacturer, native.model,
            f"#{native.id}", native.app_version_name) if x)[:190]
    web_backup = select(Inbox.id).where(Inbox.event_key == key, Inbox.subscription_id == sid,
        Inbox.session_id == session_id).exists()
    session = (await db.execute(select(UserSession.user_agent, web_backup).where(
        UserSession.id == session_id, UserSession.user_id == uid))).first()
    if not session:
        return "web_unknown", None
    return ("fallback" if session[1] else "web"), device_label(session[0])[:190]


async def record_receipt(db, token, opened, *, native=None):
    mac, _, value = token.partition(".")
    if not mac.isascii() or not hmac.compare_digest(signature(value), mac):
        return False
    expires, sub, session, user, key = value.split(".", 4)
    if int(expires) < time():
        return False
    sid, session_id, uid = int(sub), int(session), int(user)
    if native is not None and native.user_id != uid:
        return False
    route, label = await receipt_identity(db, key, sid, session_id, uid, native)
    if key.startswith("dispatch:"):
        row = PushDispatchDelivery
        fields = {"received_at": func.coalesce(row.received_at, func.now()),
                  "receipt_route": func.coalesce(row.receipt_route, route),
                  "receipt_device": func.coalesce(row.receipt_device, label)}
        if opened:
            fields["opened_at"] = func.coalesce(row.opened_at, func.now())
        stmt = update(row).where(row.job_id == select(PushDispatchJob.id).where(
            PushDispatchJob.key == key).scalar_subquery(), row.subscription_id == sid,
            row.session_id == session_id, row.user_id == uid).values(**fields)
        delivery_id = await db.scalar(stmt.returning(row.id))
        if delivery_id is None:
            logger.warning("Receipt unmatched: event=%s subscription=%s session=%s user=%s action=%s",
                           key, sid, session_id, uid, "opened" if opened else "received")
            raise DeliveryNotFound()
    else:
        event_id = await db.scalar(select(OaNotificationOutbox.id).where(OaNotificationOutbox.key == key))
        if event_id is None:
            return False
        row = OfficePushReceipt
        stmt = insert(row).values(event_id=event_id, subscription_id=sid, session_id=session_id,
                                  user_id=uid, receipt_route=route, receipt_device=label, received_at=func.now(), opened_at=func.now() if opened else None)
        stmt = (stmt.on_conflict_do_update(index_elements=[row.event_id, row.subscription_id, row.session_id],
                set_={"opened_at": func.coalesce(row.opened_at, func.now())}) if opened
                else stmt.on_conflict_do_nothing())
        await db.execute(stmt)
    from app.models.push_dispatch import AndroidNotification
    await db.execute(update(AndroidNotification).where(AndroidNotification.event_key == key,
        AndroidNotification.subscription_id == sid, AndroidNotification.session_id == session_id,
        AndroidNotification.state == "web_showing").values(state="web_seen", lease_until=None))
    await db.commit()
    # Do not let optional inbox cleanup undo a verified device receipt.
    if key.startswith(("dispatch:evaluation:", "dispatch:notice:")):
        try:
            from app.services.evaluation_alerts import received
            await received(db, uid, key)
            await db.commit()
        except Exception:
            await db.rollback()
            logger.warning("Evaluation inbox cleanup deferred", exc_info=True)
    return True
