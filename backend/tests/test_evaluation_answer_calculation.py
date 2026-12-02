from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from openpyxl import load_workbook

from app.models.evaluation_process import EvaluationAnswer
from app.schemas.evaluation_process import AnswerOut, MyAnswerOut
from app.services.evaluation_process_service import EvaluationProcessService
from app.services.evaluation_report_xlsx import build_site_period_report_xlsx


@pytest.mark.asyncio
async def test_persisted_weights_survive_question_removal_and_export():
    answer = EvaluationAnswer(
        id=1, question_id=None, score=40, question_text_snapshot="مسئولیت‌پذیری",
        question_type_snapshot="rating", comment="خصوصی",
        scoring_basis={"category": "رفتاری", "category_weight": 30, "question_weight": 60},
    )
    db = AsyncMock()
    row, = await EvaluationProcessService(db)._enrich_answers_with_options([answer])
    db.execute.assert_not_called()
    assert MyAnswerOut.model_validate(row).calculation.total_points == pytest.approx(7.2)
    assert "comment" not in MyAnswerOut.model_validate(row).model_dump()
    assert AnswerOut.model_validate(row).calculation.category_points == 24
    report = dict(site_name="سایت", period_title="دوره", overall_average_score=57.7964, overall_count=1, departments=[])
    detail = dict(department="", first_name="", last_name="", personnel_code="01", total_score=57.7964,
                  question="مسئولیت‌پذیری", answer="متوسط", options="", score=40, comment="", calculation=row["calculation"])
    book = load_workbook(BytesIO(build_site_period_report_xlsx(report, [detail])))
    sheet = book["سوال و پاسخ"]
    assert [sheet.cell(2, col).value for col in range(11, 17)] == ["رفتاری", 60, 30, 24, pytest.approx(7.2), "زمان ثبت نهایی"]
    assert sheet["O2"].number_format == "0.00"
