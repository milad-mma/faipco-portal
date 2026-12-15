"""Global policies are restricted to administrators, regardless of selected site."""
import json
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_superuser
from app.db.session import get_db
from app.services import retention as service

router = APIRouter(dependencies=[Depends(require_superuser)])
Module = Literal["tracking", "presence", "android", "errors", "sync"]


async def report(db, module, draft=None):
    values = await service.settings(db)
    now = datetime.now(timezone.utc)
    result = {}
    for key in service.MODULES[module]:
        cfg = draft[key] if draft else service.schedule(values, key)
        result[key] = dict(config=cfg, last=json.loads(values.get(f"retention.last.{key}", "null")),
                           **await service.stats(db, key, cfg.days, now))
        if key == "dispatch":
            result[key]["enabled"] = "retention.config.dispatch" in values
    return result


def check(module, data):
    if set(data) != set(service.MODULES[module]):
        raise HTTPException(422, "دسته‌های نگهداری معتبر نیستند.")


@router.get("/{module}")
async def read(module: Module, db: AsyncSession = Depends(get_db)):
    return await report(db, module)


@router.post("/{module}/preview")
async def preview(module: Module, data: dict[str, service.Schedule], db: AsyncSession = Depends(get_db)):
    check(module, data)
    return await report(db, module, data)


@router.put("/{module}")
async def save(module: Module, data: dict[str, service.Schedule], db: AsyncSession = Depends(get_db)):
    check(module, data)
    for key in service.MODULES[module]:
        await service.lock(db, key)
        values = await service.settings(db)
        if f"retention.config.{key}" not in values or service.schedule(values, key) != data[key]:
            since = datetime.now(service.TEHRAN).strftime("%Y-%m-%d %H:%M")
            await service.store(db, "since." + key, since)
        await service.store(db, "config." + key, data[key].model_dump_json())
    result = await report(db, module)
    await db.commit()
    return result
