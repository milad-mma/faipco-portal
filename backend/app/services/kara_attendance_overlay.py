"""
لایه‌ی «مرخصی/ماموریت/تقویم کاری» روی گزارش تردد ماهانه - فقط برای سایت‌های کاراوب.

این ماژول از SQL Server کاراوب می‌خواند که در هر روز/تردد، چه علامت مرخصی یا
ماموریتی ثبت شده، کدام روزها غیرکاری هستند و شیفت هر روز چه ساعتی است.
خروجی آن در monthly_attendance_service روی گزارش تردد قرار می‌گیرد.

کاراوب مرخصی/ماموریت را در دو جای مختلف ثبت می‌کند:

روزانه (مرخصی استحقاقی، استعلاجی، ماموریت روزانه، ...):
    یک ردیف در Mor_Mam با بازه S_Date..E_Date و Type = شماره کارت.
    فقط ردیف‌های «مصرف» (Inc_Type = 0 برای مرخصی استحقاقی، NULL برای بقیه)
    و فقط کارت‌های روزانه (Cards.IsDay = 1) - ردیف‌های افزایش خودکار ماهانه
    (Inc_Type=6) و کسر ساعتی ماهانه (Inc_Type=2) کنار گذاشته می‌شوند.

ساعتی (مرخصی ساعتی، ماموریت ساعتی):
    روی خودِ تردد: DataFile.Status = شماره کارت (مثلاً ۱۷ مرخصی شخصی،
    ۹ ماموریت). این علامت یا از خودِ دستگاه (کارت مرخصی/ماموریت) می‌آید یا
    از تأیید درخواست. بازه‌ی آن به «ورود» یا «خروج» بودن تردد بستگی دارد
    مدت نمایش از فاصلهٔ ترددها به دست می‌آید و معادل کسر از مانده نیست.
      - تردد ورود (اول، سوم، ... روز): از خروج قبلی - یا شروع شیفت اگر اولین
        تردد است - تا همین تردد. مثال: ورود ۰۸:۱۳ با کارت مرخصی، شیفت ۰۶:۳۰
        -> مرخصی ۰۶:۳۰ تا ۰۸:۱۳ (۱:۴۳)
      - تردد خروج (دوم، چهارم، ...): از همین تردد تا ورود بعدی - یا پایان
        شیفت اگر ورودی بعدش نیست. مثال: خروج ۰۸:۵۲ و ورود ۱۰:۳۱ -> ۱:۳۹

نام همه جدول/ستون‌ها از تنظیمات سایت می‌آید (app/services/kara_schema.py).

همه چیز فقط خواندنی است و اگر هر بخش شکست بخورد، گزارش اصلی تردد
بدون این لایه نمایش داده می‌شود (مثل تقویم تعطیلات).
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict

import jdatetime
import pymssql

from app.core.kara_pool import connection_key, pooled_connect
from app.core.security import decrypt_secret
from app.models.site import SiteConnection
from app.services.kara_schema import KaraNames

# نوع کارت برای نمایش در گزارش
KIND_LEAVE = "leave"
KIND_MISSION = "mission"
KIND_OTHER = "other"

# تعداد ستون‌های تردد کارکرد روزانه کاراوب (Card1..Card24)
DAILY_WORK_CARDS = 24


def _quote(name: str) -> str:
    """نام ستون SQL Server را در [ ] محصور می‌کند و «]» داخل نام را دوبرابر می‌کند تا نام نتواند از کوته خارج شود."""
    return "[" + name.replace("]", "]]") + "]"


def _open_raw_connection(conn: SiteConnection):
    """اتصال pymssql به SQL Server سایت با رمز رمزگشایی‌شده و timeout ده ثانیه."""
    return pymssql.connect(
        server=conn.host,
        port=str(conn.port),
        database=conn.database_name,
        user=conn.username,
        password=decrypt_secret(conn.password_encrypted),
        timeout=10,
        login_timeout=10,
    )


def _connect(conn: SiteConnection):
    """اتصال به دیتابیس منبع از استخر (app/core/kara_pool)؛ close() اتصال را به استخر برمی‌گرداند، نه اینکه ببندد."""
    return pooled_connect(connection_key(conn), lambda: _open_raw_connection(conn))


def _clean_title(title: str | None) -> str:
    """عنوان کارت را تمیز می‌کند: فاصله‌های تکراری و شماره‌ی انتهایی حذف می‌شود («ماموریت اداری ساعتی1» -> «ماموریت اداری ساعتی»)."""
    # فاصله‌های تکراری به یک فاصله تبدیل و شماره‌ی انتهایی (لاتین یا فارسی) حذف می‌شود
    cleaned = re.sub(r"\s+", " ", title or "").strip()
    return re.sub(r"\s*[0-9۰-۹]+$", "", cleaned).strip()


def _is_thursday(date_int: int) -> bool:
    """آیا تاریخ شمسی فشرده (YYYYMMDD) پنجشنبه است؛ شیفت پنجشنبه ساعت جداگانه دارد."""
    j = jdatetime.date(date_int // 10000, (date_int // 100) % 100, date_int % 100)
    return j.togregorian().weekday() == 3  # weekday: دوشنبه=0 ... پنجشنبه=3


def adjacent_date(date_int: int, offset: int) -> int:
    """تاریخ شمسی فشرده (YYYYMMDD) روز مورد نظر را با رعایت مرز ماه و سال برمی‌گرداند."""
    j = jdatetime.date(date_int // 10000, (date_int // 100) % 100, date_int % 100) + jdatetime.timedelta(days=offset)
    return j.year * 10000 + j.month * 100 + j.day


def next_jalali_date(date_int: int) -> int:
    return adjacent_date(date_int, 1)


def hourly_interval(times: list[int | None], index: int, bounds: tuple[int, int] | None) -> tuple[int | None, int | None]:
    """
    بازه‌ی مرخصی/ماموریت ساعتیِ کارتِ زده‌شده روی times[index] را برمی‌گرداند.
    ورودی: لیست ترددهای روز (HHMM، ممکن است از ۲۴۰۰ بیشتر باشد = روز بعد)، اندیس تردد و بازه‌ی شیفت (شروع، پایان) یا None.
    ورود (اندیس زوج): از خروج قبلی یا شروع شیفت تا همین تردد؛ خروج (اندیس فرد): از همین تردد تا ورود بعدی یا پایان شیفت.
    """
    # تردد ورود
    if index % 2 == 0:
        start = times[index - 1] if index > 0 else (bounds[0] if bounds else None)
        return start, times[index]
    # تردد خروج
    end = times[index + 1] if index + 1 < len(times) else (bounds[1] if bounds else None)
    return times[index], end


def _civil_key(day: int, clock: int) -> tuple[int, int]:
    return (next_jalali_date(day) if clock >= 2400 else day, clock % 2400)


def _raw_owner(day, clock, previous, bounds, prev_flag):
    """Only unassigned punches enter this path. Never flip a known CardN."""
    today, prior = bounds.get(day), bounds.get(previous)
    if prev_flag:
        return previous, clock + 2400
    in_previous = prior and prior[0] <= clock + 2400 <= prior[1]
    in_today = today and today[0] <= clock <= today[1]
    if in_previous and in_today:
        return None
    if in_previous:
        return previous, clock + 2400
    if in_today:
        return day, clock
    if today and clock < today[0]:
        # In a roster gap, use an early arrival only on the start side
        # of the gap. A morning exit after overtime stays out of the evening.
        def minutes(value):
            return value // 100 * 60 + value % 100

        prior_end = max(0, minutes(prior[1]) - 1440) if prior else 0
        if minutes(today[0]) - minutes(clock) < minutes(clock) - prior_end:
            return day, clock
    return None


def report_intervals(rows_by_date: dict, overlay: dict) -> dict:
    """Map a unique physical punch to (shift day, from, to) for display only.

    DailyWork slots are authoritative, including times expressed as 24xx..47xx.
    Unmatched raw records may extend an unfinished shift but never renumber its
    existing slots. Unknown ownership leaves a label without a guessed duration.
    """
    bounds = dict(overlay.get("shift_times") or {})
    previous_flags = overlay.get("previous_day", set())
    ambiguous = set(overlay.get("ambiguous", ()))
    slots = {}
    assigned = set()
    for day, info in (overlay.get("shift_days") or {}).items():
        if info.get("bounds"):
            bounds[day] = info["bounds"]
        times = list(info.get("slots", info["cards"]))
        slots[day] = times
        for t in times:
            if t is None:
                continue
            key = _civil_key(day, t)
            if key in assigned:
                ambiguous.add(key)
            assigned.add(key)

    pending = defaultdict(list)
    for day, rows in rows_by_date.items():
        previous = adjacent_date(day, -1)
        for t, count in Counter(r["AttendanceTime"] for r in rows).items():
            key = day, t
            if count > 1:
                ambiguous.add(key)
            if key in assigned:
                continue
            owner = _raw_owner(day, t, previous, bounds, key in previous_flags)
            if owner:
                shift, clock = owner
                pending[shift].append(clock)

    # A missing or ambiguous raw punch can invalidate parity only for the
    # unconfirmed tail, never for a different shift or an earlier known card.
    for day, extras in pending.items():
        times = slots.setdefault(day, [])
        last = max((x for x in times if x is not None), default=-1)
        for clock in sorted(extras):
            if clock <= last:
                continue
            if _civil_key(day, clock) in ambiguous:
                break
            if bounds.get(day) and clock > bounds[day][1]:
                # Overtime cannot extend a provisional leave past shift end.
                break
            if clock >= 2400 and not times:
                # A lone morning punch is not evidence of an evening entry.
                break
            times.append(clock)

    result = {}
    for day, times in slots.items():
        window = bounds.get(day)
        for i, t in enumerate(times):
            if t is None:
                continue
            key = _civil_key(day, t)
            if key in ambiguous or key not in overlay["punch_status"]:
                continue
            start, end = hourly_interval(times, i, window)
            if start is None or end is None or start >= end or any(
                _civil_key(day, x) in ambiguous or not (0 <= x < 4800 and x % 100 < 60)
                for x in (start, end)
            ):
                start = end = None
            result[key] = (day, start, end)
    return result


def _kind_for_card_type(card_type) -> str:
    """Cards.CardType کاراوب را به نوع نمایشی تبدیل می‌کند: ۳ = ماموریت، ۵/۷ = مرخصی (با/بدون حقوق)، بقیه = سایر."""
    if card_type == 3:
        return KIND_MISSION
    if card_type in (5, 7):
        return KIND_LEAVE
    return KIND_OTHER


def previous_month_times(first, rows, overlay):
    """Only explicit evidence can colour a punch. Never infer ownership from clock time."""
    prior = adjacent_date(first, -1)
    owners = defaultdict(list)
    for day, info in overlay.get("shift_days", {}).items():
        if day in (prior, first):
            for clock in info["cards"]:
                if 0 <= clock < 4800 and clock % 100 < 60:
                    owners[_civil_key(day, clock)].append(day)
    result = set()
    for clock, count in Counter(r["AttendanceTime"] for r in rows).items():
        key = first, clock
        if count != 1 or key in overlay.get("ambiguous", ()):
            continue
        if owners[key] == [prior] or (not owners[key] and key in overlay.get("previous_day", ())):
            result.add(clock)
    return result


def _hhmm(value, *, monthly=False):
    """KaraWeb durations are HHMM, including totals above 24 hours."""
    if not isinstance(value, int) or value <= 0 or value % 100 >= 60:
        return None
    if not monthly and value > 2400:
        return None
    return value // 100 * 60 + value % 100


def _group_minutes(row):
    # The group policy, not the debit in Mor_Mam, determines reported hours.
    if row["Policy"] == 4:
        return _hhmm(row["FixedTime"])
    if row["Policy"] == 1:
        return _hhmm(row["ThursdayTime" if _is_thursday(row["WorkDay"]) else "RegularTime"])
    return None


def _daily_minutes(cur, n, emp, lo, hi, branch, daily_rows):
    """Read only the dates in the report, including both adjacent shift boundaries.

    Recheck consumption and branch at source. Joining on MAX(Date) retains
    conflicting ties so we can suppress ambiguous days instead of picking one.
    """
    dates = set()
    for r in daily_rows:
        if int(r["CardNo"]) != 57:
            continue
        day, end = max(lo, int(r["SDate"])), min(hi, int(r["EDate"]))
        while day <= end:
            dates.add(day)
            if day == end:
                break
            day = next_jalali_date(day)
    if not dates or not n.has("mor_mam", "branch_code"):
        return {}, {}

    params = {f"d{i}": day for i, day in enumerate(sorted(dates))}
    calendar = " UNION ALL ".join(f"SELECT %({key})s AS WorkDay" for key in params)
    params["emp"] = emp
    m = lambda key: n.c("mor_mam", key)
    site = f"m.{m('branch_code')}"
    scope = ""
    if branch is not None:
        params["branch"] = branch
        scope = f" AND {site} = %(branch)s"

    # Existing sites may predate the optional EmpGrps mapping.
    history = n.t("emp_grps") if n.has("emp_grps") else "[EmpGrps]"
    def hist(key, default):
        return n.c("emp_grps", key) if n.has("emp_grps", key) else default

    person = hist("emp_no", "[Emp_No]")
    effective = hist("date", "[Date]")
    group = hist("new_grp_no", "[NewGrp_No]")
    shift_join = ""
    regular = thursday = "NULL"
    if n.can_read_work_calendar:
        w = lambda key: n.c("daily_work", key)
        s = lambda key: n.c("shifts", key)
        shift_join = (
            f" LEFT JOIN {n.t('daily_work')} w ON w.{w('emp_no')} = %(emp)s "
            f"AND w.{w('date')} = d.WorkDay AND w.[BranchCode] = {site} "
            f"LEFT JOIN {n.t('shifts')} s ON s.{s('shift_no')} = w.{w('shift_no')} "
        )
        if n.has("shifts", "kasr_gh"):
            regular = f"s.{s('kasr_gh')}"
        if n.has("shifts", "kasr_gh5"):
            thursday = f"s.{s('kasr_gh5')}"

    cur.execute(
        f"SELECT d.WorkDay, {site} AS SiteCode, h.{group} AS HistoryGroup, "
        f"k.[Grp_No] AS MonthGroup, k.[R_Esth] AS DayCount, k.[R2T_Esth] AS MonthTime, "
        f"g.[Kasr_EsthType] AS [Policy], g.[Kasr_Esth] AS FixedTime, "
        f"{regular} AS RegularTime, {thursday} AS ThursdayTime "
        f"FROM ({calendar}) d JOIN {n.t('mor_mam')} m ON m.{m('emp_no')} = %(emp)s "
        f"AND m.{m('type')} = 57 AND m.{m('inc_type')} = 0{scope} "
        f"AND d.WorkDay BETWEEN m.{m('s_date')} AND COALESCE(m.{m('e_date')}, m.{m('s_date')}) "
        f"LEFT JOIN {history} h ON h.{person} = %(emp)s AND h.{effective} = "
        f"(SELECT MAX(p.{effective}) FROM {history} p WHERE p.{person} = %(emp)s "
        f"AND p.{effective} <= d.WorkDay) "
        f"LEFT JOIN [Karkerd] k ON k.[Emp_No] = %(emp)s AND k.[BranchCode] = {site} "
        f"AND k.[Year] = d.WorkDay / 10000 AND k.[Month] = d.WorkDay / 100 - (d.WorkDay / 10000) * 100 "
        f"LEFT JOIN [Groups] g ON g.[BranchCode] = {site} "
        f"AND g.[Grp_No] = COALESCE(h.{group}, k.[Grp_No]) {shift_join}",
        params,
    )
    by_day = defaultdict(list)
    for row in cur.fetchall():
        by_day[row["WorkDay"]].append(row)

    amounts, checks = {}, {}
    for day, rows in by_day.items():
        if len(rows) != 1:
            continue
        row = rows[0]
        if row["HistoryGroup"] is None and row["MonthGroup"] is None:
            # Employee is a snapshot, never proof of a historical or future group.
            from app.services.monthly_attendance_service import _today_jalali_int

            if day != _today_jalali_int():
                continue
            try:
                cur.execute(
                    f"SELECT g.[Kasr_EsthType] AS [Policy], g.[Kasr_Esth] AS FixedTime "
                    f"FROM {n.employee_table} e JOIN [Groups] g ON g.[Grp_No] = e.[Grp_No] "
                    f"AND g.[BranchCode] = e.[BranchCode] WHERE e.{n.employee_emp_no} = %(emp)s "
                    f"AND e.[BranchCode] = %(branch)s",
                    {"emp": emp, "branch": row["SiteCode"]},
                )
                current = list(cur.fetchall())
            except (pymssql.Error, RuntimeError):
                continue
            if len(current) != 1:
                continue
            row = {**row, **current[0]}
        amount = _group_minutes(row)
        if amount:
            amounts[day] = amount
        if row["DayCount"] and row["MonthTime"]:
            checks[day] = (row["SiteCode"], row["DayCount"], _hhmm(row["MonthTime"], monthly=True))
    return amounts, checks


def check_month(days, checks):
    """Compare only complete, comparable months. Never allocate a monthly total."""
    if not checks:
        return
    marks = []
    evidence = set()
    for day in days:
        mark = day["daily_absence"]
        if not mark or mark["code"] != 57 or day["is_holiday"]:
            continue
        date = int(day["date"].replace("/", ""))
        if date not in checks or not mark.get("minutes"):
            return
        evidence.add(checks[date])
        marks.append(mark)
    if len(evidence) == 1:
        _, count, total = evidence.pop()
        if total and count == len(marks) and sum(m["minutes"] for m in marks) != total:
            for mark in marks:
                mark.pop("minutes", None)


def fetch_overlay_sync(
    conn: SiteConnection, n: KaraNames, emp_no: int, from_date: int, to_date: int, branch_value: int | None = None, *, calendar_only: bool = False
) -> dict:
    """
    علامت‌های مرخصی/ماموریت، تقویم کاری و شیفت‌های یک پرسنل را در یک بازه از کاراوب می‌خواند (همگام).
    ورودی: اتصال سایت، نام‌های نگاشت‌شده (KaraNames)، شماره‌ی پرسنل، بازه‌ی تاریخ شمسی فشرده و کد شعبه‌ی اختیاری.
    خروجی:
      {
        "punch_status": {(date, time): status, ...}   # فقط Status غیرصفر
        "daily": {date: card_no, ...}                 # روزهای مرخصی/ماموریت روزانه
        "cards": {card_no: {"title": str, "kind": str}, ...}
        "work_calendar": {date: is_off_day, ...}      # فقط روزهایی که کارکرد روزانه دارند
        "shift_times": {date: (start, end)}, "shift_days": {date: {"bounds", "cards"}}, "daily_enabled": bool
      }
    هر بخش فقط اگر جدول/ستون‌هایش نگاشت شده باشد خوانده می‌شود.
    """
    M = lambda role: n.c("mor_mam", role)  # noqa: E731  # نام ستون جدول Mor_Mam بر اساس نقش
    punch_status: dict = {}
    previous_day = set()
    ambiguous = set()
    daily_rows: list = []
    work_calendar: dict[int, bool] = {}
    shift_times: dict[int, tuple[int, int]] = {}
    shift_days: dict[int, dict] = {}
    cards: dict[int, dict] = {}
    connection = _connect(conn)
    try:
        with connection.cursor(as_dict=True) as cur:
            # ساعتی: علامت مرخصی/ماموریت روی خودِ تردد (ستون Status جدول تردد)
            if not calendar_only and n.can_read_hourly_marks:
                status_col = n.c("datafile", "status")
                # PrevDay applies even to an ordinary (unmarked) exit. Keep all
                # occurrences to detect duplicate timestamps without choosing a row.
                prev = n.c("datafile", "prev_day") if n.has("datafile", "prev_day") else "0"
                cur.execute(
                    f"SELECT {n.df_date} AS DateInt, {n.df_time} AS TimeInt, "
                    f"{status_col} AS Status, {prev} AS PrevDay "
                    f"FROM {n.df_table} WHERE {n.df_emp_no} = %(e)s AND {n.df_date} BETWEEN %(f)s AND %(t)s",
                    {"e": emp_no, "f": from_date, "t": to_date},
                )
                seen = set()
                for r in cur.fetchall():
                    key = (r["DateInt"], r["TimeInt"])
                    if key in seen:
                        ambiguous.add(key)
                    seen.add(key)
                    if r.get("PrevDay"):
                        previous_day.add(key)
                    if r["Status"]:
                        punch_status[key] = int(r["Status"])
                for key in ambiguous:
                    punch_status.pop(key, None)

            # روزانه: جدول مرخصی/ماموریت روزانه (فقط کارت‌های روزانه و ردیف‌های مصرف)
            if not calendar_only and n.can_read_daily_marks:
                cur.execute(
                    f"SELECT m.{M('type')} AS CardNo, m.{M('s_date')} AS SDate, "
                    f"ISNULL(m.{M('e_date')}, m.{M('s_date')}) AS EDate "
                    f"FROM {n.t('mor_mam')} m JOIN {n.cards_table} c ON c.{n.cards_no} = m.{M('type')} "
                    f"WHERE m.{M('emp_no')} = %(e)s AND c.{n.c('cards', 'is_day')} = 1 "
                    f"AND (m.{M('inc_type')} = 0 OR m.{M('inc_type')} IS NULL) "
                    f"AND m.{M('s_date')} <= %(t)s AND ISNULL(m.{M('e_date')}, m.{M('s_date')}) >= %(f)s "
                    f"ORDER BY m.{M('ref_number')}",
                    {"e": emp_no, "f": from_date, "t": to_date},
                )
                daily_rows = list(cur.fetchall())

            # تقویم کاری: روز غیرکاری این پرسنل (جمعه یا استراحت شیفتی) روزی است که
            # شماره‌ی شیفتش در کارکرد روزانه، در جدول شیفت‌ها تعریف نشده باشد
            if n.can_read_work_calendar:
                W = lambda role: n.c("daily_work", role)  # noqa: E731  # ستون جدول کارکرد روزانه
                S = lambda role: n.c("shifts", role)  # noqa: E731  # ستون جدول شیفت‌ها
                sh_no = S("shift_no")
                # ساعت شیفت فقط وقتی خوانده می‌شود که همه‌ی ستون‌های شروع/پایان (عادی و پنجشنبه) نگاشت شده باشند
                with_times = all(
                    n.has("shifts", r)
                    for r in ("start_time", "start_time5", "end_time", "end_time5", "added_day", "added_day5")
                )
                with_cards = with_times and n.has("daily_work", "card_prefix")  # ترددهای روز (Card1..Card24)
                extra_sql = ""
                # ستون‌های اختیاری کوئری بر اساس نگاشت موجود
                if with_times:
                    extra_sql += (
                        f", s.{S('start_time')} AS StartTime, s.{S('start_time5')} AS StartTime5, "
                        f"s.{S('end_time')} AS EndTime, s.{S('end_time5')} AS EndTime5, "
                        f"s.{S('added_day')} AS AddedDay, s.{S('added_day5')} AS AddedDay5"
                    )
                if with_cards:
                    prefix = n.raw("daily_work", "card_prefix")
                    extra_sql += "".join(f", w.{_quote(f'{prefix}{i}')} AS C{i}" for i in range(1, DAILY_WORK_CARDS + 1))
                cur.execute(
                    f"SELECT w.{W('date')} AS DateInt, CASE WHEN s.{sh_no} IS NULL THEN 1 ELSE 0 END AS IsOff{extra_sql} "
                    f"FROM {n.t('daily_work')} w LEFT JOIN {n.t('shifts')} s ON s.{sh_no} = w.{W('shift_no')} "
                    f"WHERE w.{W('emp_no')} = %(e)s AND w.{W('date')} BETWEEN %(f)s AND %(t)s",
                    {"e": emp_no, "f": from_date, "t": to_date},
                )
                # برای هر روز: وضعیت غیرکاری، بازه‌ی شیفت و ترددهای ثبت‌شده در کارکرد روزانه
                for r in cur.fetchall():
                    date_int = int(r["DateInt"])
                    work_calendar[date_int] = bool(r["IsOff"])
                    bounds = None
                    # بازه‌ی شیفت روز کاری؛ پنجشنبه ساعت جداگانه (ستون‌های *5) دارد
                    if with_times and not r["IsOff"]:
                        thursday = _is_thursday(date_int)
                        start = r["StartTime5"] if thursday else r["StartTime"]
                        end = r["EndTime5"] if thursday else r["EndTime"]
                        added = r["AddedDay5"] if thursday else r["AddedDay"]
                        if start is not None and end is not None:
                            # مثل کاراوب: ساعت روز بعد = +۲۴۰۰
                            bounds = (int(start), int(end) + (2400 if added else 0))
                            shift_times[date_int] = bounds
                    # ترددهای روز به ترتیب ستون‌ها (فقط مقادیر غیر NULL)
                    if with_cards:
                        times = [int(r[f"C{i}"]) for i in range(1, DAILY_WORK_CARDS + 1) if r.get(f"C{i}") is not None]
                        shift_days[date_int] = {"bounds": bounds, "cards": times}
                        if not calendar_only:
                            # Preserve CardN parity even when an intermediate card is NULL.
                            slots = [r.get(f"C{i}") for i in range(1, DAILY_WORK_CARDS + 1)]
                            while slots and slots[-1] is None:
                                slots.pop()
                            shift_days[date_int]["slots"] = [int(x) if x is not None else None for x in slots]

            # عنوان و نوع کارت‌هایی که در علامت‌های ساعتی یا روزانه دیده شدند
            card_nos = set(punch_status.values()) | {int(r["CardNo"]) for r in daily_rows}
            if card_nos and n.has_cards and getattr(n.leave, "card_lookup_desc_column", None):
                placeholders = ", ".join(f"%(c{i})s" for i in range(len(card_nos)))
                params = {f"c{i}": c for i, c in enumerate(sorted(card_nos))}
                card_type_sql = (
                    f"{n.c('cards', 'card_type')} AS CardType" if n.has("cards", "card_type") else "NULL AS CardType"
                )
                # جدول کارت‌ها عنوان سفارشی هر شعبه را دارد (Card_No در چند شعبه تکرار می‌شود)؛
                # اگر ستون شعبه نگاشت شده باشد فقط ردیف شعبه‌ی همین سایت خوانده می‌شود
                branch_sql = ""
                if n.has("cards", "branch_code") and branch_value is not None:
                    branch_sql = f" AND {n.c('cards', 'branch_code')} = %(branch)s"
                    params["branch"] = branch_value
                cur.execute(
                    f"SELECT {n.cards_no} AS CardNo, {n.cards_title} AS Title, {card_type_sql} "
                    f"FROM {n.cards_table} WHERE {n.cards_no} IN ({placeholders}){branch_sql}",
                    params,
                )
                for r in cur.fetchall():
                    cards[int(r["CardNo"])] = {
                        "title": _clean_title(r.get("Title")),
                        "kind": _kind_for_card_type(r.get("CardType")),
                    }
            minutes, checks = {}, {}
            if any(int(r["CardNo"]) == 57 for r in daily_rows):
                try:
                    minutes, checks = _daily_minutes(cur, n, emp_no, from_date, to_date, branch_value, daily_rows)
                except (pymssql.Error, KeyError, TypeError, ValueError, OverflowError, RuntimeError):
                    # A site without optional columns still gets the original report.
                    minutes = {}
    finally:
        connection.close()

    # باز کردن بازه‌های روزانه (S_Date..E_Date) به روزهای تکی داخل بازه‌ی گزارش
    daily: dict[int, int] = {}
    for r in daily_rows:
        start, end = int(r["SDate"]), int(r["EDate"])
        # The report can now span Nowruz. Iterate valid Jalali dates only.
        date_int, last = max(start, from_date), min(end, to_date)
        while date_int <= last:
            daily[date_int] = int(r["CardNo"])
            if date_int == last:
                break
            date_int = next_jalali_date(date_int)

    return {
        "punch_status": punch_status,
        **({} if calendar_only else {"previous_day": previous_day, "ambiguous": ambiguous}),
        "daily": daily,
        **({"daily_checks": checks} if checks else {}),
        **({"daily_minutes": minutes} if minutes else {}),
        "cards": cards,
        "work_calendar": work_calendar,
        "shift_times": shift_times,
        "shift_days": shift_days,  # ترددهای هر روزِ شیفت از کارکرد روزانه (ساعت بعد از نیمه‌شب = +۲۴۰۰)
        "daily_enabled": n.can_read_daily_marks,  # «غیبت» فقط وقتی قابل‌تشخیص است که مرخصی/ماموریت روزانه خوانده شده باشد
    }


def is_enabled(n: KaraNames) -> bool:
    """آیا حداقل یکی از بخش‌های این لایه (ساعتی، روزانه، تقویم کاری) برای سایت نگاشت شده است."""
    return n.can_read_hourly_marks or n.can_read_daily_marks or n.can_read_work_calendar
