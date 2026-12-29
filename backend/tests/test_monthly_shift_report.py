"""Synthetic punches only; no live data, credentials or KaraWeb changes."""

from types import SimpleNamespace as NS
from unittest.mock import AsyncMock

import pytest

from app.services import kara_attendance_overlay as kara
from app.services import monthly_attendance_service as report
from app.services.kara_schema import ATTENDANCE_SCHEMA_DEFAULTS, KaraNames

DAY = 14050701
PREV = 14050631
NEXT = 14050702
NIGHT = (1830, 2630)
MORNING = (630, 1430)


def raw(items):
    return [dict(AttendanceDate=d, AttendanceTime=t) for d, times in items.items() for t in times]


async def monthly(monkeypatch, punches, shifts, statuses, flags=(), year=1405, month=7, extra=None):
    ov = {
        "shift_days": {d: dict(bounds=b, cards=times) for d, (b, times) in shifts.items()},
        "shift_times": {d: b for d, (b, _) in shifts.items() if b},
        "punch_status": statuses,
        "previous_day": set(flags),
        "daily": {},
        **(extra or {}),
    }
    monkeypatch.setattr(report, "_get_month_sources_cached", AsyncMock(return_value=(raw(punches), set(), ov)))
    result = await report.get_monthly_attendance(
        NS(db_type=report.DbType.mssql, id=1),
        NS(id=2),
        personnel_code="101",
        year=year,
        month=month,
        kara_names=object(),
        type_titles={17: "Leave", 9: "Mission"},
    )
    return result["days"]


@pytest.mark.asyncio
@pytest.mark.parametrize("prev_cards,flag", [([1824], True), ([1824], False), ([1824, 3028], False), ([], True)])
@pytest.mark.parametrize("status", [17, 9])
async def test_first_evening_survives_stray_morning(monkeypatch, prev_cards, flag, status):
    shifts = {PREV: (NIGHT, prev_cards), DAY: (NIGHT, [1934, 3028]), NEXT: (NIGHT, [1838, 3030])}
    rows = {PREV: [1824], DAY: [628, 1934], NEXT: [628, 1838]}
    days = await monthly(monkeypatch, rows, shifts, {(DAY, 1934): status}, [(DAY, 628)] if flag else [])
    assert len(days) == 30 and days[0]["transits"] == ["06:28", "19:34"]
    assert days[1]["transits"] == ["06:28", "18:38"]
    (mark,) = days[0]["hourly_absences"]
    assert (mark["from"], mark["to"], mark["minutes"], mark["code"]) == ("18:30", "19:34", 64, status)
    assert days[0]["transit_marks"] == [None, mark] and not days[1]["hourly_absences"]


@pytest.mark.asyncio
@pytest.mark.parametrize("last,first", [(14031230, 14040101), (14041229, 14050101), (14060631, 14060701)])
@pytest.mark.parametrize("known", [False, True])
async def test_two_sides_of_month_count_gap_only_once(monkeypatch, last, first, known):
    assert kara.next_jalali_date(last) == first and kara.adjacent_date(first, -1) == last
    shifts = {last: (NIGHT, [1830, 2345, 2415, 2630] if known else []), first: (MORNING, [630, 1430])}
    rows = {last: [1830, 2345], first: [15, 230, 630, 1430]}
    statuses = {(last, 2345): 9, (first, 15): 9}
    for d in [last, first]:
        days = await monthly(monkeypatch, rows, shifts, statuses, year=d // 10000, month=d // 100 % 100)
        if d == last:
            assert days[-1]["transits"] == ["18:30", "23:45"]
            (gap,) = days[-1]["hourly_absences"]
            assert (gap["from"], gap["to"], gap["minutes"]) == ("23:45", "00:15", 30)
        else:
            assert days[0]["transits"] == ["00:15", "02:30", "06:30", "14:30"]
            assert days[0]["transit_marks"][0]["minutes"] == 30
            assert not days[0]["hourly_absences"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bounds,slots,punch,minutes",
    [
        (MORNING, [700, 1430], 700, 30),
        (MORNING, [615, 1300], 1300, 90),
        (MORNING, [630, 815, 1000, 1430], 1000, 105),
        (NIGHT, [1829, 2500], 2500, 90),
        (NIGHT, [1815, 2359, 2400, 2630], 2400, 1),
        (NIGHT, [1830, 2430, 2500, 3030], 2430, 30),
        (NIGHT, [1930, 3030], 1930, 60),
        ((2200, 3000), [2230, 2600], 2600, 240),
    ],
)
@pytest.mark.parametrize("known", [True, False])
async def test_day_night_begin_mid_end(monkeypatch, bounds, slots, punch, minutes, known):
    rows = {DAY: [t for t in slots if t < 2400], NEXT: [t % 2400 for t in slots if t >= 2400]}
    key = (NEXT if punch >= 2400 else DAY, punch % 2400)
    days = await monthly(monkeypatch, rows, {DAY: (bounds, slots if known else [])}, {key: 17})
    (mark,) = days[0]["hourly_absences"]
    assert mark["minutes"] == minutes


@pytest.mark.asyncio
async def test_partial_day_never_renumber_and_no_guesses(monkeypatch):
    days = await monthly(
        monkeypatch,
        {DAY: [201, 635, 800, 850, 1130, 1430]},
        {DAY: (MORNING, [635, 800, 1130, 1430])},
        {(DAY, 635): 17, (DAY, 850): 9, (DAY, 1130): 17},
        [(DAY, 201)],
    )
    assert [m["minutes"] for m in days[0]["hourly_absences"]] == [5, 210]
    assert days[0]["transit_marks"][3]["minutes"] is None


@pytest.mark.asyncio
async def test_duplicate_and_unknown(monkeypatch):
    days = await monthly(
        monkeypatch,
        {DAY: [700, 700, 1400], NEXT: [100, 230]},
        {DAY: (MORNING, [700, 1400])},
        {(DAY, 700): 17, (NEXT, 230): 9},
    )
    for day in days[:2]:
        assert not day["hourly_absences"]
        assert all(m is None or m["minutes"] is None for m in day["transit_marks"])


@pytest.mark.asyncio
async def test_halo_dates_are_not_report_rows(monkeypatch):
    calls = []

    def fetch(conn, mapping, emp, lo, hi):
        calls.append((lo, hi))
        return raw({PREV: [1700], DAY: [635], 14050801: [630, 700]})

    def overlay(conn, n, emp, lo, hi, branch):
        calls.append((lo, hi))
        return dict(shift_days={}, daily={}, punch_status={})

    monkeypatch.setattr(report, "_fetch_raw_rows_single_column_sync", fetch)
    monkeypatch.setattr(kara, "fetch_overlay_sync", overlay)
    monkeypatch.setattr(report, "_fetch_holidays_sync", lambda *a: set())

    async def direct(key, loader):
        return await loader()

    monkeypatch.setattr(report, "_get_month_sources_cached", direct)
    result = await report.get_monthly_attendance(
        NS(id=5, db_type=report.DbType.mssql),
        NS(id=6, mapping_mode="single_column"),
        personnel_code="101",
        year=1405,
        month=7,
        kara_names=NS(can_read_hourly_marks=True),
    )
    assert calls == [(PREV, 14050801)] * 2
    assert len(result["days"]) == 30 and result["max_transits_in_month"] == 1


@pytest.mark.parametrize("calendar_only", [False, True])
@pytest.mark.parametrize("prev_mapped", [True, False])
def test_read_only_source(monkeypatch, calendar_only, prev_mapped):
    schema = dict(ATTENDANCE_SCHEMA_DEFAULTS)
    if not prev_mapped:
        schema.pop("datafile.prev_day")
    n = KaraNames(
        None,
        NS(
            kara_schema=schema,
            mapping_mode="single_column",
            table_name="DataFile",
            personnel_code_column="Emp_No",
            date_column="Date",
            time_column="Time",
        ),
    )
    queries = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

        def execute(self, sql, params):
            assert sql.lstrip().startswith("SELECT")
            queries.append(sql)

        def fetchall(self):
            if "FROM [DataFile]" in queries[-1]:
                return [
                    dict(DateInt=DAY, TimeInt=455, Status=0, PrevDay=int(prev_mapped)),
                    dict(DateInt=DAY, TimeInt=1934, Status=17, PrevDay=0),
                ]
            return [
                dict(
                    DateInt=DAY,
                    IsOff=0,
                    StartTime=1830,
                    EndTime=230,
                    AddedDay=1,
                    StartTime5=1830,
                    EndTime5=230,
                    AddedDay5=1,
                    C1=1934,
                    C3=2600,
                )
            ]

    monkeypatch.setattr(kara, "_connect", lambda _: NS(cursor=lambda **kw: Cursor(), close=lambda: None))
    result = kara.fetch_overlay_sync(None, n, 101, PREV, NEXT, calendar_only=calendar_only)
    assert result["shift_days"][DAY]["cards"] == [1934, 2600]
    if calendar_only:
        assert len(queries) == 1 and "slots" not in result["shift_days"][DAY]
    else:
        assert len(queries) == 2
        assert ("[PrevDay]" in queries[0]) == prev_mapped
        assert result["previous_day"] == ({(DAY, 455)} if prev_mapped else set())
        assert result["shift_days"][DAY]["slots"] == [1934, None, 2600]
        assert result["punch_status"] == {(DAY, 1934): 17}


@pytest.mark.asyncio
async def test_mark_only_on_next_month_exit(monkeypatch):
    end, first = 14041229, 14050101
    shifts = {end: (NIGHT, [1825, 2500]), first: (MORNING, [705, 1430])}
    rows = {end: [1825], first: [100, 705, 1430]}
    marks = {(first, 100): 17, (first, 705): 9}
    for y, m in [(1404, 12), (1405, 1)]:
        days = await monthly(monkeypatch, rows, shifts, marks, year=y, month=m)
        if m == 12:
            (mark,) = days[-1]["hourly_absences"]
            assert mark["minutes"] == 90 and mark["code"] == 17
        else:
            (mark,) = days[0]["hourly_absences"]
            assert mark["minutes"] == 35 and mark["code"] == 9
            assert days[0]["transit_marks"][0]["minutes"] == 90


@pytest.mark.asyncio
async def test_prev_day_excludes_ordinary_punch_inside_new_shift(monkeypatch):
    ov = {PREV: (NIGHT, [1830]), DAY: (MORNING, [])}
    rows = {PREV: [1830], DAY: [635, 700, 1430]}
    days = await monthly(monkeypatch, rows, ov, {(DAY, 700): 17}, [(DAY, 635)])
    assert days[0]["hourly_absences"][0]["minutes"] == 30
    assert days[0]["transits"] == ["06:35", "07:00", "14:30"]


@pytest.mark.asyncio
async def test_dailywork_preserves_missing_slot(monkeypatch):
    slots = {DAY: dict(cards=[630, 1110, 1400], slots=[630, None, 1110, 1400], bounds=MORNING)}
    days = await monthly(
        monkeypatch, {DAY: [630, 1110, 1400]}, {}, {(DAY, 1110): 9, (DAY, 1400): 17}, extra={"shift_days": slots}
    )
    assert [m["minutes"] for m in days[0]["hourly_absences"]] == [None, 30]


@pytest.mark.asyncio
async def test_unknown_pair_of_conflicting_marks(monkeypatch):
    days = await monthly(
        monkeypatch,
        {DAY: [630, 930, 1030, 1430]},
        {DAY: (MORNING, [630, 930, 1030, 1430])},
        {(DAY, 930): 9, (DAY, 1030): 17},
    )
    assert [m["minutes"] for m in days[0]["hourly_absences"]] == [None, None]


@pytest.mark.asyncio
async def test_overtime_does_not_extend_unfinished_shift(monkeypatch):
    days = await monthly(monkeypatch, {DAY: [630, 1300, 1600]}, {DAY: (MORNING, [630, 1300])}, {(DAY, 1300): 17})
    assert days[0]["hourly_absences"][0]["minutes"] == 90


@pytest.mark.asyncio
async def test_ordinary_day_without_overlay(monkeypatch):
    rows = raw({DAY: [630, 1520]})
    monkeypatch.setattr(report, "_get_month_sources_cached", AsyncMock(return_value=(rows, {2}, None)))
    result = await report.get_monthly_attendance(
        NS(id=8, db_type=report.DbType.mssql), NS(id=5), personnel_code="101", year=1405, month=7
    )
    assert result["days"][0]["transits"] == ["06:30", "15:20"]
    assert result["days"][1]["day_status"] == "holiday"
    assert not result["days"][0]["hourly_absences"]


@pytest.mark.asyncio
@pytest.mark.parametrize("cards,flag,expected", [([3005], False, True), ([], True, True), ([], False, False)])
async def test_new_year_colour(monkeypatch, cards, flag, expected):
    first = 14050101
    days = await monthly(monkeypatch, {first: [605, 1900]}, {14041229: (NIGHT, cards)}, {},
                         [(first, 605)] if flag else [], month=1)
    assert days[0].get("previous_month") == ([True, False] if expected else None)
    assert days[0]["transits"] == ["06:05", "19:00"]


@pytest.mark.parametrize("times,current,amb", [([610, 610], [], set()), ([610], [610], set()), ([610], [], {(DAY, 610)})])
def test_no_guess(times, current, amb):
    extra = dict(previous_day={(DAY, 610)}, shift_days={DAY: dict(cards=current)}, ambiguous=amb)
    assert not kara.previous_month_times(DAY, raw({DAY: times}), extra)


@pytest.mark.parametrize("minutes,amount,expected", [
    (-480, -800, 480), (-240, -400, 240), (-393, -633, 393), (None, -730, 450),
    (-378, None, 378), (-480, -400, None), (400, 640, None), (None, -260, None), (0, 0, None),
])
def test_exact_consumption(minutes, amount, expected):
    assert kara._amount_minutes(dict(Minutes=minutes, Amount=amount)) == expected


@pytest.mark.parametrize("shifts,expected", [
    ({PREV: 360, DAY: 240}, {PREV: 360, DAY: 240}),
    ({PREV: 480, DAY: 120}, {PREV: 480, DAY: 120}),
    ({PREV: 480, DAY: 240}, {}), ({DAY: 600}, {}), ({PREV: None, DAY: 600}, {}),
])
def test_no_repeat_across_month(shifts, expected):
    span = dict(FirstDay=PREV, LastDay=DAY, Minutes=-600, Amount=-1000)
    assert kara._allocate([span], shifts) == expected
    assert kara._allocate([span, span], shifts) == {}


@pytest.mark.asyncio
async def test_manual_colour_and_minutes_do_not_change_status(monkeypatch):
    extra = dict(daily={DAY: 57, NEXT: 80}, daily_minutes={DAY: 393},
                 cards={57: dict(title="مرخصی روزانه استحقاقی", kind="leave"),
                        80: dict(title="غيبت روزانه", kind="leave")})
    first, second, *_ = await monthly(monkeypatch, {}, {}, {}, extra=extra)
    assert first["daily_absence"]["minutes"] == 393
    assert second["daily_absence"]["is_absence"]
    assert second["day_status"] == first["day_status"] == "leave"


def test_read_only_per_site_thursday():
    class Names:
        def has(self, *args):
            return True

        can_read_work_calendar = True

        def c(self, group, role):
            return f"[{role}]"

        def t(self, group):
            return f"[{group}]"

    thu = next(d for d in range(DAY, DAY + 7) if kara._is_thursday(d))
    wed = kara.adjacent_date(thu, -1)

    class Cursor:
        def execute(self, sql, params):
            assert sql.startswith("SELECT")
            if "mor_mam" in sql:
                assert params["b"] == 3 and "[inc_type] = 0" in sql
                self.rows = [dict(FirstDay=wed, LastDay=thu, Minutes=-690, Amount=-1130)]
            else:
                assert params == dict(e=101, f=wed, t=thu)
                self.rows = [dict(WorkDay=d, Regular=730, ThursdayAmount=400) for d in (wed, thu)]

        def fetchall(self):
            return self.rows

    assert kara._daily_minutes(Cursor(), Names(), 101, thu, thu, 3) == {wed: 450, thu: 240}
