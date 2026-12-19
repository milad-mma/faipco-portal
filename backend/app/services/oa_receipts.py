"""Reconcile OA receipts without waiting for the external provider or sending a push."""
from sqlalchemy import select
from app.core.oa_receipt_v181 import confirmed_delivery
from app.db.session import AsyncSessionLocal
from app.models.office_automation import OaNotificationOutbox as Office
from app.models.push_dispatch import OfficePushReceipt as Receipt


async def reconcile_office(db, event):
    if not (event.payload or {}).get("_delivery"):
        return
    rows = (await db.scalars(select(Receipt).where(Receipt.event_id == event.id))).all()
    if not rows:
        return
    result = confirmed_delivery(event.payload, event.status,
                                [(r.subscription_id, r.session_id, r.user_id) for r in rows])
    for row in rows:
        row.needs_reconcile = False
    if not result:
        return
    event.payload, event.status = result
    if event.status == "pending":
        return
    if event.sent_at is None:
        event.sent_at = max(r.received_at for r in rows)
    event.last_error = None if event.status == "sent" else "unaccepted_targets_or_devices"


async def reconcile_ready(db, event_id=None):
    # Mark only the receipts actually read. A concurrent insert remains eligible
    # for the next sweep if the worker has already taken its last snapshot.
    dirty = select(Receipt.event_id).where(Receipt.needs_reconcile.is_(True))
    if event_id is not None:
        dirty = dirty.where(Receipt.event_id == event_id)
    events = await db.scalars(select(Office).where(Office.id.in_(dirty))
                              .order_by(Office.id).limit(50)
                              .with_for_update(key_share=True, skip_locked=True)
                              .execution_options(populate_existing=True))
    for event in events.all():
        await reconcile_office(db, event)
        if not (event.payload or {}).get("_delivery"):
            # No binding was saved for legacy events. Preserve the receipt only.
            for row in await db.scalars(select(Receipt).where(Receipt.event_id == event.id)):
                row.needs_reconcile = False
    await db.commit()


async def sweep_office_receipts():
    async with AsyncSessionLocal() as db:
        await reconcile_ready(db)
