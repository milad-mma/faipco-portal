from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.services.evaluation_process_service import (
    EvaluationPeriodStatus, EvaluationProcessError, EvaluationProcessService,
    EvaluationStatus, _edit_until,
)


def period_at(now):
    return SimpleNamespace(status=EvaluationPeriodStatus.active, is_disabled=False,
                           incomplete_closed=False, start_date=now, end_date=now + timedelta(days=1))


def test_edit_window():
    now = datetime.now(timezone.utc)
    period = period_at(now)
    assert _edit_until(period, now) == period.end_date
    assert _edit_until(period, now - timedelta(seconds=1)) is None
    assert _edit_until(period, period.end_date) is None
    assert _edit_until(period_at(now.replace(tzinfo=None)), now) == period.end_date
    for flag in ("incomplete_closed", "is_disabled"):
        blocked = period_at(now)
        setattr(blocked, flag, True)
        assert _edit_until(blocked, now) is None
    for status in (EvaluationPeriodStatus.closed, EvaluationPeriodStatus.archived):
        period.status = status
        assert _edit_until(period, now) is None


@pytest.mark.asyncio
async def test_expired_active_period_cannot_reopen_before_scheduler_runs():
    db = AsyncMock()
    db.get.return_value = period_at(datetime.now(timezone.utc) - timedelta(days=2))
    service = EvaluationProcessService(db)
    entry = SimpleNamespace(status=EvaluationStatus.submitted, was_edited=False,
                            assignment=SimpleNamespace(period_id=1))
    service._get_owned_evaluation = AsyncMock(return_value=entry)
    with pytest.raises(EvaluationProcessError):
        await service.reopen_for_edit(1, 2)
    db.commit.assert_not_awaited()
    assert entry.status == EvaluationStatus.submitted and not entry.was_edited
