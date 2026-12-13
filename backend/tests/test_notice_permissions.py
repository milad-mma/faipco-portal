from pathlib import Path
from runpy import run_path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.models.notice import NoticeTargetType as Target
from app.services.notice_service import NoticeService


def test_seed_keeps_only_supported_notice_grants():
    seed = Path(__file__).resolve().parents[2] / "scripts" / "seed_permissions.py"
    config = run_path(str(seed))
    codes = dict(config["DEFAULT_PERMISSIONS"]).keys()
    obsolete = {"notices.create", "notices.target.role"}
    assert not obsolete.intersection(codes)
    assert {"notices.view", "notices.target.all", "notices.target.site",
            "notices.target.department", "notices.target.employee",
            "notices.payroll", "notices.attendance_card", "notices.attachments"} <= codes
    for role in config["ADDITIONAL_ROLES"].values():
        assert not obsolete.intersection(role["permissions"])


@pytest.mark.asyncio
async def test_supervisor_and_target_permissions_are_independent():
    user = SimpleNamespace(id=20, is_superuser=False)
    department = SimpleNamespace(supervisor_user_id=20, site_id=7)
    employee = SimpleNamespace(department_id=3, site_id=7)
    db = AsyncMock()
    db.get.side_effect = [department, employee, department]
    service = NoticeService(db)
    service._has_permission = AsyncMock(return_value=False)
    assert await service._can_target(user, Target.department, 3)
    assert await service._can_target(user, Target.employee, 4)
    service._has_permission.assert_not_awaited()
    assert not await service._can_target(user, Target.role, 1)
    assert not await service._can_target(user, Target.site, 7)
    service._has_permission.assert_awaited_once_with(user, "notices.target.site", site_id=7)
