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
    (مطابق محاسبه‌ی کارکرد روزانه‌ی کاراوب، ستون S_Sha):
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


def next_jalali_date(date_int: int) -> int:
    """تاریخ شمسی فشرده (YYYYMMDD) روز بعد را برمی‌گرداند."""
    j = jdatetime.date(date_int // 10000, (date_int // 100) % 100, date_int % 100) + jdatetime.timedelta(days=1)
    return j.year * 10000 + j.month * 100 + j.day


def hourly_interval(times: list[int], index: int, bounds: tuple[int, int] | None) -> tuple[int | None, int | None]:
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


def _kind_for_card_type(card_type) -> str:
    """Cards.CardType کاراوب را به نوع نمایشی تبدیل می‌کند: ۳ = ماموریت، ۵/۷ = مرخصی (با/بدون حقوق)، بقیه = سایر."""
    if card_type == 3:
        return KIND_MISSION
    if card_type in (5, 7):
        return KIND_LEAVE
    return KIND_OTHER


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
                cur.execute(
                    f"SELECT {n.df_date} AS DateInt, {n.df_time} AS TimeInt, {status_col} AS Status "
                    f"FROM {n.df_table} WHERE {n.df_emp_no} = %(e)s AND {n.df_date} BETWEEN %(f)s AND %(t)s "
                    f"AND {status_col} <> 0",
                    {"e": emp_no, "f": from_date, "t": to_date},
                )
                punch_status = {(r["DateInt"], r["TimeInt"]): int(r["Status"]) for r in cur.fetchall()}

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
    finally:
        connection.close()

    # باز کردن بازه‌های روزانه (S_Date..E_Date) به روزهای تکی داخل بازه‌ی گزارش
    daily: dict[int, int] = {}
    for r in daily_rows:
        start, end = int(r["SDate"]), int(r["EDate"])
        # تاریخ‌ها فشرده (YYYYMMDD) هستند؛ شمارش عددی، اعداد نامعتبر (ماه/روز خارج از محدوده) را رد می‌کند
        for date_int in range(max(start, from_date), min(end, to_date) + 1):
            if 1 <= date_int % 100 <= 31 and 1 <= (date_int // 100) % 100 <= 12:
                daily[date_int] = int(r["CardNo"])

    return {
        "punch_status": punch_status,
        "daily": daily,
        "cards": cards,
        "work_calendar": work_calendar,
        "shift_times": shift_times,
        "shift_days": shift_days,  # ترددهای هر روزِ شیفت از کارکرد روزانه (ساعت بعد از نیمه‌شب = +۲۴۰۰)
        "daily_enabled": n.can_read_daily_marks,  # «غیبت» فقط وقتی قابل‌تشخیص است که مرخصی/ماموریت روزانه خوانده شده باشد
    }


def is_enabled(n: KaraNames) -> bool:
    """آیا حداقل یکی از بخش‌های این لایه (ساعتی، روزانه، تقویم کاری) برای سایت نگاشت شده است."""
    return n.can_read_hourly_marks or n.can_read_daily_marks or n.can_read_work_calendar
