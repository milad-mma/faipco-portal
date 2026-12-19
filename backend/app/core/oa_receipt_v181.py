"""Pure OA delivery reducer shared with migration 181. Keep its input contract stable."""


def confirmed_delivery(payload, status, receipts):
    """Match the exact snapshot, never a later login using the same subscription."""
    tracking = (payload or {}).get("_delivery")
    if not tracking or status not in {"pending", "skipped", "sent", "failed", "partial"}:
        return None
    bindings = tracking.get("bindings") or {}
    users = tracking.get("recipient_user_ids")
    groups = {name: set(tracking.get(name) or []) for name in ("remaining", "sent", "failed", "stale")}
    known = set().union(*groups.values())
    confirmed = {sid for sid, session, user in receipts
                 if sid in known and bindings.get(str(sid)) == session
                 and (users is None or user in users)}
    if not confirmed:
        return None
    groups["sent"].update(confirmed)
    for name in ("remaining", "failed", "stale"):
        groups[name].difference_update(confirmed)
    # A closed queue must not be reactivated by a delayed click.
    if status != "pending" and groups["remaining"]:
        groups["failed"].update(groups["remaining"])
        groups["remaining"].clear()
    if groups["remaining"]:
        result = "pending"
    elif groups["failed"] or groups["stale"]:
        result = "partial"
    else:
        result = "sent"
    updated = {**tracking, **{k: sorted(v) for k, v in groups.items()}}
    return {**payload, "_delivery": updated}, result
