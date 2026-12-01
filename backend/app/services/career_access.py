from sqlalchemy import select, or_, true
from app.core.permission_grants import grants_subquery
from app.models.careers import CareerApplication as Case, CareerOpening as Opening
from app.models.user import User


def grant_users(site_id=None):
    g = grants_subquery()
    stmt = select(g.c.user_id).where(g.c.code == "careers.manage")
    if site_id is not None:
        stmt = stmt.where(or_(g.c.site_id.is_(None), g.c.site_id == site_id))
    return stmt


def visible_cases(user):
    if user.is_superuser:
        return true()
    g = grants_subquery()
    openings = select(Opening.id).where(
        Opening.owner_id == user.id,
        user.id == g.c.user_id,
        g.c.code == "careers.manage",
        or_(g.c.site_id.is_(None), g.c.site_id == Opening.site_id),
    )
    return or_(Case.opening_id.is_(None), Case.opening_id.in_(openings))


async def recipients(db, opening=None):
    scope = grant_users(opening.site_id if opening else None)
    stmt = select(User.id).where(
        User.is_active.is_(True), or_(User.is_superuser.is_(True), User.id.in_(scope))
    )
    if opening:
        stmt = stmt.where(User.id == opening.owner_id)
    return set((await db.scalars(stmt)).all())
