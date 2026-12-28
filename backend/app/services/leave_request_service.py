"""
سرویس «درخواست مرخصی/ماموریت» - روی جدول خام WF_Requests در دیتابیس منبع
سایت (کاراوب) هم می‌خواند و هم می‌نویسد (INSERT/UPDATE/DELETE)، با همان الگوی
اتصال و Quote کردن نام جدول/ستون که در گزارش تردد ماهانه استفاده می‌شود.

بخش‌های فایل:
    - توابع همگام (sync) سطح ماژول: اتصال به دیتابیس منبع، خواندن/درج/به‌روزرسانی/حذف
      درخواست، خواندن جدول‌های مرجع (WF_Action، Cards، WF_OperationTypes)،
      نظرهای تأییدکننده در WF_Reviews و پیدا کردن مدیر از زنجیره سازمانی.
      این‌ها همیشه با asyncio.to_thread از سرویس فراخوانی می‌شوند.
    - ارسال اعلان Push در پس‌زمینه به درخواست‌دهنده/تأییدکننده.
    - کلاس LeaveRequestService: ثبت درخواست (ساعتی، روزانه، تردد فراموش‌شده)،
      حذف، لیست‌ها (خودم / کارتابل تأییدکننده / همه‌ی سایت)، تصمیم‌گیری،
      ویرایش مدیریتی و Lookupهای پنل ادمین؛ همراه با اعمال اثر تأیید در کارکرد
      کاراوب از طریق kara_attendance_writeback.
    - _normalize_row: تبدیل ردیف خام دیتابیس به دیکشنری پایدار برای Schemaها.

امنیت: نام جدول/ستون فقط از LeaveRequestMapping (تنظیم‌شده توسط Admin با
مجوز sites.manage) می‌آید و با _quote مخصوص نوع دیتابیس احاطه می‌شود؛
مقادیر واقعی همیشه Parameterized هستند.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta

import pymssql
import pymysql
import pymysql.cursors
import psycopg2
import psycopg2.extras
import jdatetime
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from contextlib import nullcontext
from app.services import notification_templates, leave_cancellation as lc, leave_effects
from app.core.leave_request_rules import (
    LeaveRequestRulesError,
    compact_time_to_minutes,
    compute_daily_duration,
    compute_hourly_duration,
    crosses_midnight,
    jalali_date_to_compact,
    can_act_on,
    kara_day_offset,
    managers_of_substitute,
    needs_reassign,
    reassign_stage,
    valid_target,
    validate_exit_after_shift,
    validate_forgotten_punch_time,
    validate_hourly_in_shift,
    pick_window,
    validate_submit_window,
    window_label,
    window_options,
)
from app.core.kara_pool import connection_key, pooled_connect
from app.core.security import decrypt_secret
from app.models.employee import Employee
from app.models.leave_request import (
    LeaveRequestApprover,
    LeaveRequestHrOfficer,
    LeaveRequestMapping,
    LeaveRequestReassignment,
    LeaveRequestType,
)
from app.models.site import AttendanceMapping, DbType, SiteConnection
from app.models.user import User
from app.services import kara_attendance_writeback as kara_wb
from app.services.kara_request_conflicts import (
    RequestConflictError, assert_no_request_overlap, assert_no_attendance_conflict,
)
from app.services import site_branch
from app.services.kara_substitute import active_substitute_codes
from app.services.kara_schema import KaraNames

logger = logging.getLogger(__name__)


class LeaveRequestError(Exception):
    """خطای قابل نمایش به کاربر در عملیات درخواست مرخصی/ماموریت؛ در لایه API به پاسخ 400 تبدیل می‌شود."""
    pass


# تردد فراموش‌شده: حداکثر چند روز گذشته قابل‌ثبت است (مثل WF_Action.RequestValidDays کاراوب)
MISSION_PLACE_MAX_LEN = 20  # طول ستون‌های Source و Distination در WF_Requests کاراوب (nvarchar(20))
FORGOTTEN_PUNCH_MAX_PAST_DAYS = 31
# حداکثر فاصله ورود تا خروج در یک درخواست (شیفت شب ۱۲ ساعته + حاشیه)
FORGOTTEN_PUNCH_MAX_SPAN_HOURS = 24
_PUNCH_LABELS = {"in": "ورود", "out": "خروج"}  # برچسب فارسی نوع تردد برای پیام‌ها و توضیحات


def _quote(db_type: DbType, name: str) -> str:
    """
    نام جدول/ستون را با علامت Quote مخصوص همان نوع دیتابیس احاطه می‌کند (` برای MySQL، " برای PostgreSQL، [] برای SQL Server).
    علامت پایانی داخل نام دوبرابر می‌شود (] → ]]، ` → ``، " → "") تا نام نتواند از Quote خارج شود، و
    «schema.table» (مثل dbo.Sections) به‌صورت جداگانه برای هر بخش Quote می‌شود ([dbo].[Sections]).
    """
    parts = name.split(".", 1) if "." in name else [name]
    if db_type == DbType.mysql:
        return ".".join("`" + p.replace("`", "``") + "`" for p in parts)
    if db_type == DbType.postgresql:
        return ".".join('"' + p.replace('"', '""') + '"' for p in parts)
    return ".".join("[" + p.replace("]", "]]") + "]" for p in parts)  # mssql


def _open_raw_connection(conn: SiteConnection):
    """
    ورودی: رکورد اتصال سایت. یک اتصال همگام به دیتابیس منبع (SQL Server /
    MySQL / PostgreSQL) با Timeout ده ثانیه باز می‌کند و شیء اتصال درایور را برمی‌گرداند.
    """
    password = decrypt_secret(conn.password_encrypted)  # رمز در دیتابیس پورتال رمزنگاری‌شده است
    # انتخاب درایور بر اساس نوع دیتابیس
    if conn.db_type == DbType.mssql:
        return pymssql.connect(
            server=conn.host,
            port=str(conn.port),
            database=conn.database_name,
            user=conn.username,
            password=password,
            timeout=10,
            login_timeout=10,
        )
    if conn.db_type == DbType.mysql:
        return pymysql.connect(
            host=conn.host,
            port=conn.port,
            database=conn.database_name,
            user=conn.username,
            password=password,
            connect_timeout=10,
            cursorclass=pymysql.cursors.DictCursor,  # تا ردیف‌ها دیکشنری باشند
        )
    if conn.db_type == DbType.postgresql:
        return psycopg2.connect(
            host=conn.host,
            port=conn.port,
            dbname=conn.database_name,
            user=conn.username,
            password=password,
            connect_timeout=10,
        )
    raise LeaveRequestError(f"نوع اتصال «{conn.db_type.value}» برای درخواست مرخصی/ماموریت پشتیبانی نمی‌شود")


def _connect(conn: SiteConnection):
    """اتصال به دیتابیس منبع از استخر (app/core/kara_pool)؛ close() اتصال را به استخر برمی‌گرداند، نه اینکه ببندد."""
    return pooled_connect(connection_key(conn), lambda: _open_raw_connection(conn))


def _dict_cursor(connection, db_type: DbType):
    """یک Cursor می‌سازد که ردیف‌ها را به‌صورت دیکشنری (نام ستون -> مقدار) برگرداند؛ روش هر درایور متفاوت است."""
    if db_type == DbType.mssql:
        return connection.cursor(as_dict=True)
    if db_type == DbType.postgresql:
        return connection.cursor(cursor_factory=psycopg2.extras.RealDictCursor)
    return connection.cursor()  # MySQL: خودِ اتصال با DictCursor ساخته شده


def _effective_branch(mapping: LeaveRequestMapping) -> int | None:
    """
    کد شعبه مؤثر: مقدار خودِ نگاشت مرخصی/ماموریت، و اگر خالی است «کد شعبه این
    سایت» از نگاشت پرسنل (در _get_mapping_and_connection روی نمونه گذاشته می‌شود).
    """
    if mapping.branch_code_value is not None:
        return mapping.branch_code_value
    return getattr(mapping, "_site_branch", None)


def _branch_filter_sql(q, mapping: LeaveRequestMapping) -> tuple[str, dict]:
    """
    ورودی: تابع Quote و نگاشت. تکه‌ی «AND ستون_شعبه = %(branch_code)s» و پارامترش را
    برمی‌گرداند تا به WHERE کوئری‌های WF_Requests اضافه شود؛ اگر شعبه نگاشت نشده، رشته خالی.
    """
    branch = _effective_branch(mapping)
    # فقط وقتی هم ستون شعبه نگاشت شده و هم مقداری برای این سایت داریم
    if mapping.branch_code_column and branch is not None:
        return f" AND {q(mapping.branch_code_column)} = %(branch_code)s", {"branch_code": branch}
    return "", {}


def _resolve_manager_emp_no_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, emp_no: int, skip_emp_nos: set[int] | None = None
) -> int | None:
    """
    ورودی: اتصال، نگاشت و کد پرسنلی درخواست‌دهنده. کد پرسنلی مدیرِ او را از
    زنجیره سازمانی کاراوب پیدا می‌کند: Employee.Sec_No -> Sections.Sec_No ->
    Sections.ManagerEmp_No (فقط‌خواندنی).

    اگر مدیرِ به‌دست‌آمده خودِ همان درخواست‌دهنده باشد (فرد، مدیر بخش خودش
    است)، از طریق ستون section_parent_column به بخش بالادستی صعود می‌کند و
    دوباره بررسی می‌کند، تا مدیرِ متفاوتی پیدا شود یا به ریشه سلسله‌مراتب برسد.
    مدیری که کدش در skip_emp_nos است (ترک کار کرده؛ کاراوب هنوز به‌روز نشده) هم همین‌طور رد می‌شود.

    خروجی None یعنی: جدول‌های زنجیره تنظیم نشده‌اند، پرسنل/بخش پیدا نشد، یا تا
    ریشه هم مدیرِ متفاوتی پیدا نشد - تا سرویس به تخصیص دستی (LeaveRequestApprover) برگردد.
    """
    # بدون نگاشت جدول پرسنل و بخش‌ها، زنجیره قابل پیمایش نیست
    if not (mapping.employee_table_name and mapping.section_table_name):
        return None
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    connection = _connect(conn)
    try:
        with _dict_cursor(connection, conn.db_type) as cur:
            # کد بخش (Sec_No) پرسنل درخواست‌دهنده
            employee_query = f"""
                SELECT {q(mapping.employee_sec_no_column)} AS {q("SecNo")}
                FROM {q(mapping.employee_table_name)}
                WHERE {q(mapping.employee_emp_no_column)} = %(emp_no)s
            """  # noqa: S608 - نام جدول/ستون فقط از تنظیمات Admin می‌آید
            cur.execute(employee_query, {"emp_no": emp_no})
            row = cur.fetchone()
            if not row or row.get("SecNo") is None:
                return None
            current_sec_no = row["SecNo"]

            # صعود در سلسله‌مراتب بخش‌ها تا پیدا شدن مدیری غیر از خودِ درخواست‌دهنده؛
            # سقف ۱۰ سطح فقط محافظ در برابر داده حلقه‌ای است.
            for _ in range(10):
                # مدیر و بخش والدِ بخش فعلی
                section_query = f"""
                    SELECT
                        {q(mapping.section_manager_emp_no_column)} AS {q("ManagerEmpNo")},
                        {q(mapping.section_parent_column)} AS {q("ParentSecNo")}
                    FROM {q(mapping.section_table_name)}
                    WHERE {q(mapping.section_sec_no_column)} = %(sec_no)s
                """  # noqa: S608
                cur.execute(section_query, {"sec_no": current_sec_no})
                section_row = cur.fetchone()
                if not section_row or section_row.get("ManagerEmpNo") is None:
                    return None
                manager_emp_no = int(section_row["ManagerEmpNo"])
                # هیچ‌کس تأییدکننده خودش نیست؛ مدیر متفاوت (و فعال) یعنی جواب پیدا شد
                if manager_emp_no != emp_no and manager_emp_no not in (skip_emp_nos or ()):
                    return manager_emp_no
                parent_sec_no = section_row.get("ParentSecNo")
                if parent_sec_no is None:
                    return None  # به ریشه رسیدیم و هنوز مدیرِ متفاوتی پیدا نشد
                current_sec_no = parent_sec_no  # یک سطح بالاتر
            return None  # سقف صعود پر شد (داده حلقه‌ای)
    finally:
        connection.close()


def _select_lookup_sync(conn: SiteConnection, table_name: str, id_column: str, desc_column: str) -> list[dict]:
    """
    ورودی: اتصال، نام جدول مرجع و نام ستون شناسه/عنوان. همه ردیف‌های یک جدول
    مرجعِ ساده (شناسه عددی + عنوان فارسی، مثل WF_Action و WF_OperationTypes) را
    فقط‌خواندنی می‌خواند و به‌صورت لیست دیکشنری با کلیدهای LookupId/LookupTitle برمی‌گرداند.
    برای پرکردن فرم «افزودن نوع درخواست» در پنل ادمین استفاده می‌شود.
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    connection = _connect(conn)
    try:
        # همه ردیف‌ها، مرتب بر اساس شناسه
        query = f"""
            SELECT {q(id_column)} AS {q("LookupId")}, {q(desc_column)} AS {q("LookupTitle")}
            FROM {q(table_name)}
            ORDER BY {q(id_column)} ASC
        """  # noqa: S608 - نام جدول/ستون فقط از تنظیمات Admin می‌آید
        with _dict_cursor(connection, conn.db_type) as cur:
            cur.execute(query)
            return list(cur.fetchall())
    finally:
        connection.close()


def _select_card_lookup_sync(conn: SiteConnection, mapping: LeaveRequestMapping) -> list[dict]:
    """
    ورودی: اتصال و نگاشت. فهرست کارت‌های جدول Cards را فقط‌خواندنی می‌خواند و
    به‌صورت لیست دیکشنری با کلیدهای LookupId/LookupTitle/LinkedActionId برمی‌گرداند.
    ستون سوم (ActionId مرتبط با هر کارت) باعث می‌شود انتخاب یک کارت در پنل ادمین،
    ActionId را هم خودکار پر کند - چون ActionId همیشه از خودِ کارت مشتق می‌شود.
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    # Card_No در چند شعبه تکرار می‌شود (عنوان سفارشی هر شعبه) - فقط کارت‌های شعبه همین سایت
    names = KaraNames(mapping)
    where_sql, params = "", {}
    branch = getattr(mapping, "_site_branch", None)
    if names.has("cards", "branch_code") and branch is not None:
        where_sql = f"WHERE {q(names.raw('cards', 'branch_code'))} = %(branch)s"
        params["branch"] = branch
    connection = _connect(conn)
    try:
        # کارت‌ها به همراه ActionId مرتبط، مرتب بر اساس Card_No
        query = f"""
            SELECT
                {q(mapping.card_lookup_id_column)} AS {q("LookupId")},
                {q(mapping.card_lookup_desc_column)} AS {q("LookupTitle")},
                {q(mapping.card_lookup_action_id_column)} AS {q("LinkedActionId")}
            FROM {q(mapping.card_lookup_table_name)}
            {where_sql}
            ORDER BY {q(mapping.card_lookup_id_column)} ASC
        """  # noqa: S608 - نام جدول/ستون فقط از تنظیمات Admin می‌آید
        with _dict_cursor(connection, conn.db_type) as cur:
            cur.execute(query, params)
            return list(cur.fetchall())
    finally:
        connection.close()


def _select_requests_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, where_sql: str, params: dict,
    *, cursor=None, conflict_lock: bool = False,
) -> list[dict]:
    """
    ورودی: اتصال، نگاشت، شرط WHERE (با نام ستون‌های Quote‌شده) و پارامترهایش.
    ردیف‌های WF_Requests مطابق شرط (به‌علاوه فیلتر شعبه سایت) را می‌خواند و با
    نام‌های ثابت (RequestId، EmpNo، StartDate، ...) مستقل از نگاشت برمی‌گرداند، جدیدترین اول.
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    branch_sql, branch_params = _branch_filter_sql(q, mapping)
    # Conflict checks span branches of the same Kara database (Emp_No is
    # unique in that database). This option is internal, never used in lists.
    if conflict_lock:
        if conn.db_type != DbType.mssql or cursor is None:
            raise ValueError("conflict_lock requires a SQL Server transaction cursor")
        branch_sql, branch_params = "", {}
    lock_sql = " WITH (UPDLOCK, HOLDLOCK)" if conflict_lock else ""
    # ستون AcceptCode (وضعیت اعمال در کاراوب؛ ۲۲ = ابطال‌شده) فقط اگر نگاشت شده باشد خوانده می‌شود
    names = KaraNames(mapping)
    accept_sql = (
        f"{q(names.raw('wf_requests', 'accept_code'))} AS {q('AcceptCode')}, "
        if names.has("wf_requests", "accept_code")
        else ""
    )
    # همه ستون‌های درخواست با نام مستعار ثابت؛ ActionId فقط اگر نگاشت شده باشد
    if conn.db_type == DbType.mssql:
        accept_sql += lc.origin_sql(mapping,q)
    query = f"""
        SELECT
            {accept_sql}{q(mapping.request_id_column)} AS {q("RequestId")},
            {q(mapping.emp_no_column)} AS {q("EmpNo")},
            {q(mapping.submitting_date_column)} AS {q("SubmittingDate")},
            {q(mapping.start_date_column)} AS {q("StartDate")},
            {q(mapping.end_date_column)} AS {q("EndDate")},
            {q(mapping.start_hour_column)} AS {q("StartHour")},
            {q(mapping.end_hour_column)} AS {q("EndHour")},
            {q(mapping.duration_column)} AS {q("Duration")},
            {q(mapping.is_final_approved_column)} AS {q("IsFinalApproved")},
            {q(mapping.approval_by_manager_column)} AS {q("ApprovalByManagerEmpNo")},
            {q(mapping.approval_date_column)} AS {q("ApprovalDate")},
            {q(mapping.operations_id_column)} AS {q("OperationsID")},
            {q(mapping.description_column)} AS {q("Description")},
            {q(mapping.cur_emp_no_column)} AS {q("CurEmpNo")},
            {q(mapping.manager_idea_column)} AS {q("ManagerIdea")},
            {q(mapping.source_column)} AS {q("Source")},
            {q(mapping.destination_column)} AS {q("Distination")},
            {q(mapping.card_no_column)} AS {q("CardNo")}{(", " + q(mapping.action_id_column) + " AS " + q("ActionId")) if mapping.action_id_column else ""}
        FROM {q(mapping.table_name)}{lock_sql}
        WHERE {where_sql} {branch_sql}
        ORDER BY {q(mapping.request_id_column)} DESC
    """  # noqa: S608 - نام جدول/ستون فقط از تنظیمات Admin می‌آید
    if cursor is not None:
        cursor.execute(query, {**params, **branch_params})
        return list(cursor.fetchall())
    connection = _connect(conn)
    try:
        with _dict_cursor(connection, conn.db_type) as cur:
            cur.execute(query, {**params, **branch_params})
            return list(cur.fetchall())
    finally:
        connection.close()



def _select_pending_assignments_sync(conn: SiteConnection, mapping: LeaveRequestMapping, codes: list[int]) -> list[dict]:
    """Only the two personnel codes needed for the dashboard count; keep the source-site branch filter."""
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    branch_sql, branch_params = _branch_filter_sql(q, mapping)
    placeholders = ", ".join(f"%(c{i})s" for i in range(len(codes)))
    params = {**{f"c{i}": c for i, c in enumerate(codes)}, **branch_params}
    origin = lc.origin_sql(mapping,q) if conn.db_type==DbType.mssql else ""
    connection = _connect(conn)
    try:
        query = (
            f"SELECT {origin}{q(mapping.request_id_column)} AS Rid, {q(mapping.emp_no_column)} AS {q('EmpNo')}, "
            f"{q(mapping.cur_emp_no_column)} AS {q('CurEmpNo')} "
            f"FROM {q(mapping.table_name)} "
            f"WHERE {q(mapping.cur_emp_no_column)} IN ({placeholders}) "
            f"AND {q(mapping.is_final_approved_column)} IS NULL {branch_sql}"
        )  # noqa: S608 — identifiers originate only from the admin-configured mapping
        with _dict_cursor(connection, conn.db_type) as cur:
            cur.execute(query, params)
            return list(cur.fetchall())
    finally:
        connection.close()


def _count_actionable_pending(rows: list[dict], cur_emp_no: int, substitutes: dict[int, int]) -> int:
    """Apply the exact same substitute/self-request restriction as the full cartable."""
    return sum(1 for r in rows if can_act_on(cur_emp_no, r.get("CurEmpNo"), r.get("EmpNo"), substitutes))


def _insert_review_sync(
    conn: SiteConnection,
    mapping: LeaveRequestMapping,
    request_id: int,
    reviewed_emp_no: int,
    description: str,
    review_type: int, cursor=None,
) -> None:
    """
    ورودی: اتصال، نگاشت، شناسه درخواست، کد پرسنلی تأییدکننده، متن نظر و نوع Review.
    یک ردیف در WF_Reviews درج می‌کند - نظر واقعی تأییدکننده آنجا ذخیره می‌شود،
    نه در WF_Requests.ManagerIdea (یک ردیف به‌ازای هر تصمیم).
    اگر جدول WF_Reviews برای این سایت نگاشت نشده باشد، بدون خطا کاری نمی‌کند.
    """
    if not mapping.wf_reviews_table_name:
        return
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    connection = None if cursor is not None else _connect(conn)
    try:
        with (nullcontext(cursor) if cursor is not None else connection.cursor()) as cur:
            # ستون‌های WF_Reviews به ترتیبی که مقادیر پایین ساخته می‌شوند
            columns = [
                mapping.wf_reviews_request_id_column,
                mapping.wf_reviews_reviewed_emp_no_column,
                mapping.wf_reviews_description_column,
                mapping.wf_reviews_type_column,
                mapping.wf_reviews_date_column,
                mapping.wf_reviews_show_to_personal_column,
            ]
            # ReviewDate فقط تاریخ است (ساعت 00:00:00) - مثل رکوردهایی که خودِ کاراوب می‌سازد
            today = kara_wb.kara_now()
            review_date = datetime(today.year, today.month, today.day)
            values = [request_id, reviewed_emp_no, description, review_type, review_date, True]  # آخری: ShowToPersonal
            columns_sql = ", ".join(q(c) for c in columns)
            placeholders = ", ".join(f"%({i})s" for i in range(len(columns)))
            params = {str(i): v for i, v in enumerate(values)}
            query = f"INSERT INTO {q(mapping.wf_reviews_table_name)} ({columns_sql}) VALUES ({placeholders})"  # noqa: S608
            cur.execute(query, params)
            if connection:
                connection.commit()
    finally:
        if connection:
            connection.close()


def _review(cur, c, m, rid, actor, note):
    if (note or "").strip():
        lc.require(m.wf_reviews_table_name and m.wf_reviews_approved_type_value is not None)
        _insert_review_sync(c,m,rid,actor,note,m.wf_reviews_approved_type_value,cursor=cur)


def _update_review_description_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, request_id: int, description: str
) -> bool:
    """
    ورودی: اتصال، نگاشت، شناسه درخواست و متن جدید نظر. متن Description آخرین
    ردیف WF_Reviews همان درخواست را به‌روز می‌کند (همان ردیفی که برای نمایش خوانده می‌شود).
    خروجی True یعنی ردیفی به‌روز شد؛ False یعنی Review ای وجود نداشت یا جدول نگاشت نشده
    (فراخوان در این حالت باید یک ردیف جدید درج کند).
    """
    if not mapping.wf_reviews_table_name:
        return False
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    connection = _connect(conn)
    try:
        with connection.cursor() as cur:
            # فقط آخرین Review به‌روز می‌شود - نه همه‌ی تاریخچه تصمیم‌ها
            names = KaraNames(mapping)
            if names.has("wf_reviews", "id"):
                # ستون شناسه نگاشت شده: ردیف با بیشترین شناسه برای این درخواست
                id_col = q(names.raw("wf_reviews", "id"))
                query = f"""
                    UPDATE {q(mapping.wf_reviews_table_name)}
                    SET {q(mapping.wf_reviews_description_column)} = %(description)s
                    WHERE {id_col} = (
                        SELECT MAX({id_col}) FROM {q(mapping.wf_reviews_table_name)}
                        WHERE {q(mapping.wf_reviews_request_id_column)} = %(request_id)s
                    )
                """  # noqa: S608
            else:
                # ستون شناسه نظر نگاشت نشده: همه نظرهای همین درخواست به‌روز می‌شوند
                query = f"""
                    UPDATE {q(mapping.wf_reviews_table_name)}
                    SET {q(mapping.wf_reviews_description_column)} = %(description)s
                    WHERE {q(mapping.wf_reviews_request_id_column)} = %(request_id)s
                """  # noqa: S608
            cur.execute(query, {"description": description, "request_id": request_id})
            updated = cur.rowcount  # تعداد ردیف‌های تغییرکرده
            connection.commit()
            return updated > 0
    finally:
        connection.close()


def _select_latest_reviews_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, request_ids: list[int]
) -> dict[int, str]:
    """
    ورودی: اتصال، نگاشت و لیست شناسه درخواست‌ها. آخرین نظر ثبت‌شده در WF_Reviews
    برای هر درخواست را می‌خواند و دیکشنری {RequestId: Description} برمی‌گرداند
    (ممکن است چند نظر پشت‌سرهم ثبت شده باشد؛ فقط آخرین مهم است).
    اگر جدول نگاشت نشده یا لیست خالی باشد، دیکشنری خالی - تا سرویس به ManagerIdea خام برگردد.
    """
    if not mapping.wf_reviews_table_name or not request_ids:
        return {}
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    connection = _connect(conn)
    try:
        with _dict_cursor(connection, conn.db_type) as cur:
            # یک placeholder نام‌دار به‌ازای هر شناسه برای عبارت IN
            id_placeholders = ", ".join(f"%(id{i})s" for i in range(len(request_ids)))
            params = {f"id{i}": rid for i, rid in enumerate(request_ids)}
            order=""
            if conn.db_type == DbType.mssql and KaraNames(mapping).has("wf_reviews","id"):
                order="ORDER BY "+KaraNames(mapping).c("wf_reviews","id")
            # همه نظرهای این درخواست‌ها (انتخاب آخرین نظر در پایتون انجام می‌شود)
            query = f"""
                SELECT
                    {q(mapping.wf_reviews_request_id_column)} AS {q("RequestId")},
                    {q(mapping.wf_reviews_description_column)} AS {q("Description")},
                    {q(mapping.wf_reviews_date_column)} AS {q("ReviewDate")}
                FROM {q(mapping.wf_reviews_table_name)}
                WHERE {q(mapping.wf_reviews_request_id_column)} IN ({id_placeholders}) {order}
            """  # noqa: S608
            cur.execute(query, params)
            rows = list(cur.fetchall())
    finally:
        connection.close()

    # برای هر درخواست، نظری با جدیدترین ReviewDate نگه داشته می‌شود (تاریخ تساوی یا خالی: ردیف بعدی برنده است)
    latest: dict[int, tuple] = {}
    for row in rows:
        rid = row.get("RequestId")
        review_date = row.get("ReviewDate")
        if rid is None:
            continue
        if rid not in latest or (review_date or datetime.min) >= (latest[rid][1] or datetime.min):
            latest[rid] = (row.get("Description"), review_date)
    return {rid: desc for rid, (desc, _) in latest.items() if desc is not None}  # نظرهای خالی حذف می‌شوند


def _locked_request_rows(cur, conn, mapping, emp_no):
    """قفل ردیف‌ها و بازه کلیدهای درخواست این پرسنل تا پایان تراکنش SQL Server."""
    col = _quote(conn.db_type, mapping.emp_no_column)
    return _select_requests_sync(
        conn, mapping, f"{col} = %(emp_no)s", {"emp_no": emp_no},
        cursor=cur, conflict_lock=True,
    )


def _check_attendance_conflicts(cur, names, candidate):
    """کنترل ثبت موجود کاراوب با همان Cursor عملیات ثبت یا تأیید؛ فقط خواندن."""
    assert_no_attendance_conflict(
        cur, names, candidate, jalali_int=kara_wb._jalali_int,
        shift_ref=kara_wb._shift_ref, match_punch=kara_wb._match_hourly_punch,
        for_approval=candidate.get("RequestId") is not None,
    )


def _check_new_kara_request(cur, conn, mapping, names, values, forgotten_cards):
    """بررسی درخواست‌های فعال و کارکرد واقعی، پیش از INSERT و در همان تراکنش."""
    candidate = _row_from_values(values)
    candidate["Duration"] = values["duration"]
    rows = _locked_request_rows(cur, conn, mapping, candidate["EmpNo"])
    if not kara_wb.is_exit_permit(candidate):
        assert_no_request_overlap(rows, candidate, forgotten_cards)
    _check_attendance_conflicts(cur, names, candidate)


def _insert_request_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, values: dict,
    *, conflict_names: KaraNames | None = None, forgotten_cards=(), capture=None, shared=None,
) -> int:
    """
    ورودی: اتصال، نگاشت و دیکشنری مقادیر با کلیدهای منطقی (emp_no، start_date، duration، ...).
    یک ردیف جدید در WF_Requests درج می‌کند و شناسه (RequestId) ردیف جدید را برمی‌گرداند؛
    روش گرفتن شناسه برای هر نوع دیتابیس متفاوت است.
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    # نگاشت نام ستون واقعی -> مقدار؛ ستون‌های اختیاری پایین‌تر اضافه می‌شوند
    column_map = {
        mapping.emp_no_column: values["emp_no"],
        mapping.submitting_date_column: values["submitting_date"],
        mapping.card_no_column: values.get("card_no", 0),  # Card_No از جدول Cards؛ پیش‌فرض ۰ اگر نوع درخواست مقداری نداشته باشد
        mapping.start_date_column: values["start_date"],
        mapping.end_date_column: values.get("end_date"),
        mapping.start_hour_column: values.get("start_hour"),
        mapping.end_hour_column: values.get("end_hour"),
        mapping.duration_column: str(values["duration"]),
        mapping.operations_id_column: values["operations_id"],
        mapping.description_column: values["description"],
        mapping.cur_emp_no_column: values["cur_emp_no"],
        mapping.is_first_time_shift_column: False,  # همیشه False نوشته می‌شود
        mapping.persian_start_date_column: values["persian_start_date"],
        mapping.application_id_column: mapping.application_id_value,
    }
    # کد شعبه فقط اگر ستونش نگاشت شده و مقداری برای این سایت داریم
    if mapping.branch_code_column and _effective_branch(mapping) is not None:
        column_map[mapping.branch_code_column] = _effective_branch(mapping)
    # مبدأ/مقصد فقط برای ماموریت
    if values.get("source") is not None:
        column_map[mapping.source_column] = values["source"]
    if values.get("destination") is not None:
        column_map[mapping.destination_column] = values["destination"]
    # ActionId اختیاری است: فقط اگر هم ستونش نگاشت شده و هم نوع درخواست مقداری داشته باشد
    if mapping.action_id_column and values.get("action_id") is not None:
        column_map[mapping.action_id_column] = values["action_id"]
    # ستون‌هایی که خودِ کاراوب هنگام ثبت پر می‌کند (از kara_attendance_writeback.submit_extra_columns)
    for extra_column, extra_value in (values.get("extra_columns") or {}).items():
        column_map[extra_column] = extra_value

    # ساخت بخش ستون‌ها و placeholderهای نام‌دار (0، 1، 2، ...)
    columns_sql = ", ".join(q(col) for col in column_map)
    placeholders = ", ".join(f"%({i})s" for i in range(len(column_map)))
    params = {str(i): val for i, val in enumerate(column_map.values())}

    connection = shared if shared is not None else _connect(conn)
    try:
        if values.get("_forgotten") and conn.db_type == DbType.mssql:
            with _dict_cursor(connection, conn.db_type) as check_cur:
                rows = _locked_request_rows(check_cur,conn,mapping,values["emp_no"])
                _check_attendance_conflicts(check_cur,values["_forgotten"],dict(_row_from_values(values),_point=True))
                if any(r["CardNo"] in forgotten_cards and r.get("IsFinalApproved") != 0
                       and r.get("AcceptCode") != 22 and r["StartDate"] == values["start_date"]
                       and r["StartHour"] == values["start_hour"] for r in rows):
                    raise RequestConflictError("برای این زمان قبلاً درخواست ثبت شده است.")
                if kara_wb.punch_exists(check_cur,values["_forgotten"],values["emp_no"],
                                        values["persian_start_date"],values["start_hour"]):
                    raise RequestConflictError("برای این زمان تردد ثبت شده است.")
        if conflict_names is not None:
            with _dict_cursor(connection, conn.db_type) as check_cur:
                _check_new_kara_request(check_cur, conn, mapping, conflict_names, values, forgotten_cards)
        with connection.cursor() as cur:
            # درج و گرفتن شناسه ردیف جدید، به روش مخصوص هر دیتابیس
            if conn.db_type == DbType.postgresql:
                query = (
                    f"INSERT INTO {q(mapping.table_name)} ({columns_sql}) VALUES ({placeholders}) "
                    f"RETURNING {q(mapping.request_id_column)}"
                )  # noqa: S608
                cur.execute(query, params)
                new_id = cur.fetchone()[0]
            elif conn.db_type == DbType.mssql:
                query = (
                    f"INSERT INTO {q(mapping.table_name)} ({columns_sql}) "
                    f"OUTPUT INSERTED.{q(mapping.request_id_column)} VALUES ({placeholders})"
                )  # noqa: S608
                cur.execute(query, params)
                new_id = cur.fetchone()[0]
            else:  # mysql
                query = f"INSERT INTO {q(mapping.table_name)} ({columns_sql}) VALUES ({placeholders})"  # noqa: S608
                cur.execute(query, params)
                new_id = cur.lastrowid  # شناسه AUTO_INCREMENT آخرین درج
            if capture is not None and conn.db_type == DbType.mssql:
                with _dict_cursor(connection,conn.db_type) as read_cursor:
                    fresh = lc.read(read_cursor,conn,mapping,int(new_id))
                    lc.require(fresh["EmpNo"] == values["emp_no"] and fresh["IsFinalApproved"] is None)
                    capture["stamp"] = lc.stamp(fresh)
                    capture["wf"] = lc.wf_stamp(read_cursor,KaraNames(mapping),int(new_id))
            if shared is None:
                connection.commit()
            return int(new_id)
    except Exception:
        if shared is None:
            connection.rollback()
        raise
    finally:
        if shared is None:
            connection.close()


def _update_request_sync(
    conn: SiteConnection, mapping: LeaveRequestMapping, request_id: int, updates: dict
) -> None:
    """
    ورودی: اتصال، نگاشت، شناسه درخواست و دیکشنری {نام ستون واقعی: مقدار جدید}.
    ستون‌های داده‌شده‌ی همان ردیف WF_Requests را (محدود به شعبه سایت) به‌روز می‌کند.
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    branch_sql, branch_params = _branch_filter_sql(q, mapping)
    # ساخت بخش SET با placeholderهای شماره‌ای
    set_clauses = ", ".join(f"{q(col)} = %({i})s" for i, col in enumerate(updates))
    params = {str(i): val for i, val in enumerate(updates.values())}
    params["request_id"] = request_id
    params.update(branch_params)

    connection = _connect(conn)
    try:
        with connection.cursor() as cur:
            # به‌روزرسانی فقط ردیف با این شناسه (و شعبه)
            query = (
                f"UPDATE {q(mapping.table_name)} SET {set_clauses} "
                f"WHERE {q(mapping.request_id_column)} = %(request_id)s {branch_sql}"
            )  # noqa: S608
            cur.execute(query, params)
            connection.commit()
    finally:
        connection.close()


def _delete_dependent_rows_sync(conn: SiteConnection, mapping: LeaveRequestMapping, request_id: int) -> None:
    """
    ورودی: اتصال، نگاشت و شناسه درخواست. همه ردیف‌های وابسته به این درخواست را
    در چهار جدول فرزند حذف می‌کند تا حذف خودِ درخواست با خطای Foreign Key
    (ON DELETE NO_ACTION) شکست نخورد:

        WF_Reviews                  (نظر تأییدکننده)
        WF_Attachment               (پیوست فایل)
        WF_MoveUp                   (صعود خودکار زمانی / ارجاع)
        WF_RequestParallelApproval  (تأیید موازی)

    هر جدولی که نامش نگاشت نشده باشد بدون خطا رد می‌شود (نصب‌های بدون آن جدول).
    """
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    names = KaraNames(mapping)
    # (نام جدول، ستون شناسه درخواست) برای هر جدول فرزند؛ مقدار False یعنی ستون نگاشت نشده
    targets = [
        (mapping.wf_reviews_table_name, mapping.wf_reviews_request_id_column),
        (mapping.wf_attachment_table_name, names.has("wf_attachment", "request_id") and names.raw("wf_attachment", "request_id")),
        (mapping.wf_moveup_table_name, names.has("wf_moveup", "request_id") and names.raw("wf_moveup", "request_id")),
        (
            mapping.wf_parallel_approval_table_name,
            names.has("wf_parallel", "request_id") and names.raw("wf_parallel", "request_id"),
        ),
    ]
    connection = _connect(conn)
    try:
        with connection.cursor() as cur:
            # حذف ردیف‌های این درخواست از هر جدول فرزندِ نگاشت‌شده، همه در یک تراکنش
            for table_name, id_column in targets:
                if not table_name or not id_column:
                    continue  # جدول یا ستون نگاشت نشده
                query = (
                    f"DELETE FROM {q(table_name)} WHERE {q(id_column)} = %(request_id)s"
                )  # noqa: S608
                cur.execute(query, {"request_id": request_id})
            connection.commit()
    finally:
        connection.close()


def _delete_request_sync(conn: SiteConnection, mapping: LeaveRequestMapping, request_id: int) -> None:
    """ورودی: اتصال، نگاشت و شناسه درخواست. خودِ ردیف WF_Requests را (محدود به شعبه سایت) حذف می‌کند؛ بررسی مجوز حذف در لایه سرویس انجام شده است."""
    q = lambda name: _quote(conn.db_type, name)  # noqa: E731
    branch_sql, branch_params = _branch_filter_sql(q, mapping)
    connection = _connect(conn)
    try:
        with connection.cursor() as cur:
            # حذف ردیف با این شناسه (و شعبه)
            query = (
                f"DELETE FROM {q(mapping.table_name)} "
                f"WHERE {q(mapping.request_id_column)} = %(request_id)s {branch_sql}"
            )  # noqa: S608
            cur.execute(query, {"request_id": request_id, **branch_params})
            connection.commit()
    finally:
        connection.close()


def _run_kara_writeback_sync(conn: SiteConnection, names: KaraNames, fn, *args):
    """
    ورودی: اتصال، نام‌های کاراوب، یک تابع از kara_attendance_writeback و آرگومان‌هایش.
    تابع را با یک Cursor دیکشنری (فقط SQL Server) در یک تراکنش واحد اجرا می‌کند
    (همه یا هیچ) و نتیجه‌اش را برمی‌گرداند؛ در صورت خطا Rollback می‌کند و خطا را بالا می‌فرستد.
    """
    connection = _connect(conn)
    try:
        with connection.cursor(as_dict=True) as cur:
            result = fn(cur, names, *args)
        connection.commit()
        return result
    except Exception:
        connection.rollback()  # هیچ تغییر نیمه‌کاره‌ای در کاراوب نماند
        raise
    finally:
        connection.close()


def _decide_kara_ordinary_sync(conn, mapping, names, expected, updates, approver, approved, forgotten_cards, receipt=None, note=None, proofs=()):
    """تصمیم و اثر مرخصی/ماموریت عادی در یک تراکنش؛ در تعارض هیچ تغییر ثبت نمی‌شود."""
    connection = _connect(conn)
    try:
        with _dict_cursor(connection, conn.db_type) as cur:
            rows = _locked_request_rows(cur, conn, mapping, expected["EmpNo"])
            request_id = expected["RequestId"]
            current = next((r for r in rows if r["RequestId"] == request_id), None)
            # The async caller already checked the manager/substitute and site.
            # Do not act on an edited/reassigned/decided row after taking locks.
            fields = ("EmpNo", "CurEmpNo", "IsFinalApproved", "AcceptCode", "StartDate", "EndDate",
                      "StartHour", "EndHour", "Duration", "CardNo", "OperationsID", "ActionId", "Description")
            if (current is None or current.get("IsFinalApproved") is not None
                    or any(current.get(k) != expected.get(k) for k in fields)):
                raise RequestConflictError("درخواست تغییر کرده یا قبلاً تصمیم‌گیری شده است. صفحه را به‌روز کنید.")
            if receipt:
                lc.require(lc.check(cur,names,conn,receipt) == current)
            forgotten = current["CardNo"] in forgotten_cards
            if approved:
                if not forgotten and not kara_wb.is_exit_permit(current):
                    assert_no_request_overlap(rows, current, forgotten_cards, exclude_id=request_id)
                _check_attendance_conflicts(cur, names, dict(current,_point=True) if forgotten else current)

            # Update still uses the original site's branch filter. Never commit
            # an effect when the corresponding request no longer belongs to it.
            q = lambda name: _quote(conn.db_type, name)
            branch_sql, branch_params = _branch_filter_sql(q, mapping)
            sets = ", ".join(f"{q(col)} = %({i})s" for i, col in enumerate(updates))
            params = {str(i): value for i, value in enumerate(updates.values())}
            cur.execute(
                f"UPDATE {q(mapping.table_name)} SET {sets} "
                f"WHERE {q(mapping.request_id_column)} = %(request_id)s "
                f"AND {q(mapping.is_final_approved_column)} IS NULL {branch_sql}",
                {**params, **branch_params, "request_id": request_id},
            )
            # Read the resulting row instead of relying on a driver's rowcount
            # (SET NOCOUNT or triggers may affect it).
            decided = _select_requests_sync(
                conn, mapping, f"{q(mapping.request_id_column)} = %(request_id)s",
                {"request_id": request_id}, cursor=cur,
            )
            if (len(decided) != 1 or decided[0].get("IsFinalApproved") is None
                    or decided[0]["IsFinalApproved"] != approved
                    or decided[0].get("ApprovalByManagerEmpNo") != approver):
                raise RequestConflictError("وضعیت درخواست تغییر کرده است. صفحه را به‌روز کنید.")
            if approved:
                current["_proofs"]=proofs
                apply = kara_wb.apply_forgotten_punch if forgotten else kara_wb.apply_on_approval
                result = apply(cur, names, current, approver,
                                                   mapping.application_id_value, current.get("_Branch") or _effective_branch(mapping) or 1)
                if result is None:
                    raise RequestConflictError("نگاشت اعمال کارکرد کاراوب کامل نیست؛ با منابع انسانی هماهنگ کنید.")
            if receipt:
                _review(cur,conn,mapping,request_id,approver,note)
                final = lc.read(cur,conn,mapping,request_id)
                lc.require(final["IsFinalApproved"] == approved and final["ApprovalByManagerEmpNo"] == approver)
                effect = {"kind":"rejected"}
                if approved:
                    lc.require(final.get("AcceptCode") == result)
                    effect = current.get("_effect")
                    if result == 8:
                        effect = {"kind":"waiting","direct":bool(current.get("_direct"))}
                    elif kara_wb.is_exit_permit(current) and not forgotten:
                        effect = {"kind":"exit"}
                    lc.require(effect)
                proof = lc.stamp(final), dict(effect,wf=lc.wf_stamp(cur,names,request_id))
        connection.commit()
        return proof if receipt else None
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def _apply_pending_kara_hourly_checked(conn, names, request, app_id, forgotten_cards, receipt=None, proofs=()):
    """اعمال بعدی ساعتی تنها اگر درخواست و کارکرد واقعی هنوز بدون تعارض باشند."""
    mapping = names.leave
    connection = _connect(conn)
    try:
        with _dict_cursor(connection, conn.db_type) as cur:
            rows = _locked_request_rows(cur, conn, mapping, request["EmpNo"])
            current = next((r for r in rows if r["RequestId"] == request["RequestId"]), None)
            fields = ("EmpNo", "StartDate", "EndDate", "StartHour", "EndHour", "Duration", "CardNo",
                      "OperationsID", "ApprovalByManagerEmpNo", "CurEmpNo")
            if (not current or current.get("IsFinalApproved") != 1
                    or current.get("AcceptCode") != kara_wb.ACCEPT_APPROVED_NOT_APPLIED
                    or any(current.get(k) != request.get(k) for k in fields)):
                return False
            # Preserve the site's authorization/scope for a row that may have moved.
            q = lambda name: _quote(conn.db_type, name)
            in_scope = _select_requests_sync(conn, mapping, f"{q(mapping.request_id_column)} = %(r)s",
                                             {"r": current["RequestId"]}, cursor=cur)
            if len(in_scope) != 1:
                return False
            assert_no_request_overlap(rows, current, forgotten_cards, exclude_id=current["RequestId"])
            _check_attendance_conflicts(cur, names, current)
            if current.get("_direct") or (receipt and receipt.effect.get("direct")):
                return False
            if receipt:
                lc.require(lc.check(cur,names,conn,receipt) == current)
            current["_proofs"]=proofs
            current["_branch"] = current.get("_Branch") or _effective_branch(mapping) or 1
            result = kara_wb.apply_pending_hourly(cur, names, current, app_id)
            if result and receipt:
                fresh = lc.read(cur,conn,mapping,current["RequestId"])
                lc.require(fresh.get("AcceptCode") == 0)
                result = lc.stamp(fresh), dict(current["_effect"],wf=lc.wf_stamp(cur,names,current["RequestId"]))
        connection.commit()
        return result
    except RequestConflictError:
        connection.rollback()
        return False  # Keep the existing approved/not-applied state; no overwrite.
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


# بازه‌ی بررسی Job اعمال بعدیِ درخواست‌های ساعتی (روز)؛ شامل درخواست‌های قبلیِ مانده روی AcceptCode=8 هم می‌شود
PENDING_APPLY_LOOKBACK_DAYS = 31


def _absolute_minutes(day: date, start_hour: int, end_hour: int) -> tuple[int, int]:
    """بازه‌ی ساعتی یک روز به دقیقه‌ی مطلق؛ پایانِ کوچک‌تر از شروع (عبور از نیمه‌شب) یعنی روز بعد."""
    base = day.toordinal() * 1440
    a = base + compact_time_to_minutes(int(start_hour))
    b = base + compact_time_to_minutes(int(end_hour))
    if b < a:
        b += 1440
    return a, b


def _to_personnel_code_int(employee: Employee) -> int:
    """کد پرسنلی (رشته) پرسنل را به عدد Emp_No کاراوب تبدیل می‌کند؛ اگر عددی نباشد خطای قابل نمایش می‌دهد."""
    try:
        return int(employee.personnel_code)
    except (TypeError, ValueError) as e:
        raise LeaveRequestError("کد پرسنلی این کارمند عددی نیست - ثبت درخواست مرخصی/ماموریت برایش ممکن نیست") from e


# اعلان Push در پس‌زمینه و با Session جداگانه ارسال می‌شود تا پاسخ HTTP منتظر
# سرویس Push مرورگر (که ممکن است کند یا در دسترس نباشد) نماند.
# نگه‌داشتن ارجاع Taskها تا قبل از اتمام توسط GC جمع نشوند.


_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _row_from_values(values: dict) -> dict:
    """مقادیر منطقی ردیف جدید (_insert_request_sync) → شکل ردیف کاراوب برای متن اعلان."""
    return {
        "EmpNo": values.get("emp_no"),
        "StartDate": values.get("start_date"),
        "EndDate": values.get("end_date"),
        "StartHour": values.get("start_hour"),
        "EndHour": values.get("end_hour"),
        "OperationsID": values.get("operations_id"),
        "ActionId": values.get("action_id"),
        "CardNo": values.get("card_no"),
    }


def _push_when(row: dict) -> str:
    """
    زمان درخواست برای متن اعلان (ارقام فارسی): روزانه «۱۴۰۵/۰۸/۱۵» یا «۱۴۰۵/۰۸/۱۵ تا ۱۴۰۵/۰۸/۱۷»، ساعتی «۱۴۰۵/۰۸/۱۵ از
    ۱۰:۰۰ تا ۱۲:۰۰»، تردد فراموش‌شده/مجوز خروج «۱۴۰۵/۰۸/۱۵ ساعت ۱۶:۳۰». row با کلیدهای ردیف کاراوب.
    """
    def jd(value) -> str:
        if value is None:
            return ""
        d = value.date() if hasattr(value, "date") else value
        return jdatetime.date.fromgregorian(date=d).strftime("%Y/%m/%d")

    def hm(value) -> str:
        v = int(value) % 2400
        return f"{v // 100:02d}:{v % 100:02d}"

    start, end = row.get("StartDate"), row.get("EndDate")
    sh, eh = row.get("StartHour"), row.get("EndHour")
    if sh is not None and int(sh) == 0 and not eh:
        sh = None  # روزانه‌ی ثبت‌شده در خودِ کاراوب با ساعت ۰
    if sh is not None and (end is None or jd(end) == jd(start)):
        if eh is None or int(eh) == 0 or int(eh) == int(sh):
            text = f"{jd(start)} ساعت {hm(sh)}"  # تردد فراموش‌شده / مجوز خروج
        else:
            text = f"{jd(start)} از {hm(sh)} تا {hm(eh)}"
    elif end is not None and jd(end) != jd(start):
        text = f"{jd(start)} تا {jd(end)}"
    else:
        text = jd(start)
    return text.translate(_FA_DIGITS)


async def unique_source_employee(db, site_id, emp_no):
    """A Kara code is unique inside one source. Fail closed on ambiguous active rows."""
    site_ids = await LeaveRequestService(db)._same_source_site_ids(site_id)
    matches = list(await db.scalars(select(Employee).where(
        Employee.site_id.in_(site_ids), Employee.personnel_code == str(emp_no),
        Employee.is_active.is_(True)).limit(2)))
    if len(matches) > 1:
        raise LeaveRequestError("کد پرسنلی در چند سایت هم‌منبع فعال است. تخصیص مسئول باید بررسی شود.")
    return matches[0] if matches else None


async def _schedule_push(site_id: int, emp_no: int, url: str, body: str, *, request_id=None, kind="event") -> None:
    """KaraWeb commits independently. Persist before returning, never mutate KaraWeb here.

    An inter-database crash gap remains; recovery needs a verified external
    event journal, not a guessed write to KaraWeb's business tables.
    """
    from uuid import uuid4
    from app.db.session import AsyncSessionLocal
    from app.services.push_dispatch import business_event_key, enqueue_event_push
    try:
        async with AsyncSessionLocal() as db:
            recipient = await unique_source_employee(db, site_id, emp_no)
            ids = set(await db.scalars(select(User.id).where(
                User.employee_id == recipient.id, User.is_active.is_(True)))) if recipient and recipient.is_enabled else set()
            await enqueue_event_push(db, ids, url, body,
                event_key=business_event_key("leave", request_id or "unknown", f"{site_id}.{uuid4().hex}", kind))
            await db.commit()
    except Exception as exc:
        logger.error("Leave push enqueue failed site=%s request=%s kind=%s error=%s",
                     site_id, request_id, kind, type(exc).__name__)


MODULE_DISABLED_MESSAGE = "درخواست مرخصی/ماموریت در حال حاضر غیرفعال است"


class LeaveRequestService:
    """
    سرویس اصلی درخواست مرخصی/ماموریت. ورودی: Session دیتابیس پورتال.
    نگاشت و اتصال هر سایت را از پورتال می‌خواند و عملیات روی WF_Requests کاراوب
    را از طریق توابع همگام سطح ماژول (در Thread جداگانه) انجام می‌دهد.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _get_mapping_and_connection(
        self, site_id: int, *, user_facing: bool = False
    ) -> tuple[LeaveRequestMapping, SiteConnection]:
        """
        ورودی: شناسه سایت. نگاشت مرخصی/ماموریت و اتصال فعال دیتابیس منبع سایت را
        برمی‌گرداند؛ اگر هرکدام تنظیم نباشد خطا می‌دهد.
        user_facing=True برای عملیات پرسنل/سرپرست (ثبت، حذف، لیست‌ها، تصمیم) -
        اگر ماژول برای این سایت از پنل ادمین غیرفعال شده باشد خطا می‌دهد؛
        عملیات مدیریتی (لیست همه، ویرایش ادمین، Lookupها) با غیرفعال بودن هم کار می‌کنند.
        """
        # نگاشت جدول WF_Requests این سایت
        mapping_result = await self.db.execute(select(LeaveRequestMapping).where(LeaveRequestMapping.site_id == site_id))
        mapping = mapping_result.scalar_one_or_none()
        if mapping is None:
            raise LeaveRequestError("قابلیت درخواست مرخصی/ماموریت برای این سایت هنوز تنظیم نشده است")
        if user_facing and mapping.is_disabled:
            raise LeaveRequestError(MODULE_DISABLED_MESSAGE)

        # اتصال دیتابیس منبع سایت (باید فعال باشد)
        conn_result = await self.db.execute(select(SiteConnection).where(SiteConnection.site_id == site_id))
        site_connection = conn_result.scalar_one_or_none()
        if site_connection is None or not site_connection.is_active:
            raise LeaveRequestError("اتصال دیتابیس این سایت تنظیم یا فعال نیست")
        # چند سایت روی یک کاراوب: «کد شعبه این سایت» از نگاشت پرسنل روی نمونه گذاشته می‌شود
        # (ویژگی غیرنگاشت‌شده، ذخیره نمی‌شود) تا هر سایت فقط درخواست‌های شعبه خودش را ببیند
        # و درخواست/کارکردش با شعبه درست ثبت شود؛ _effective_branch از آن استفاده می‌کند.
        mapping._site_branch = site_branch.as_int(await site_branch.get_site_branch_value(self.db, site_id))
        return mapping, site_connection

    async def _get_kara_names(self, site_id: int, mapping: LeaveRequestMapping, site_connection) -> KaraNames | None:
        """
        ورودی: شناسه سایت، نگاشت مرخصی و اتصال. نام‌های جدول/ستون کاراوب را از دو
        نگاشت همین سایت (مرخصی/ماموریت + تردد) به‌صورت KaraNames برمی‌گرداند.
        فقط برای SQL Server؛ در غیر این صورت None (هیچ اثری در کارکرد کاراوب اعمال نمی‌شود).
        اینکه کدام بخش واقعاً اجرا شود را خودِ KaraNames بر اساس نگاشت‌شدن جدول‌ها تعیین می‌کند.
        """
        if site_connection.db_type != DbType.mssql:
            return None
        # نگاشت تردد همین سایت (ممکن است نباشد)
        attendance = (
            await self.db.execute(select(AttendanceMapping).where(AttendanceMapping.site_id == site_id))
        ).scalar_one_or_none()
        return KaraNames(mapping, attendance)

    async def _get_approver_employee_id(self, department_id: int | None) -> int | None:
        """ورودی: شناسه واحد. شناسه پرسنلِ تأییدکننده‌ی دستی آن واحد (LeaveRequestApprover) را برمی‌گرداند؛ اگر تعیین نشده None."""
        if department_id is None:
            return None
        # تخصیص دستی تأییدکننده به واحد
        result = await self.db.execute(
            select(LeaveRequestApprover.approver_employee_id).where(
                LeaveRequestApprover.department_id == department_id
            )
        )
        return result.scalar_one_or_none()

    async def _resolve_approver_emp_no(self, employee: Employee, mapping, site_connection) -> int:
        """
        ورودی: پرسنل درخواست‌دهنده، نگاشت و اتصال. کد پرسنلی سرپرست (تأییدکننده اول)
        را برمی‌گرداند: اول از زنجیره سازمانی کاراوب (Employee.Sec_No -> Sections.ManagerEmp_No)؛
        اگر جواب نداد (جدول‌ها تنظیم نشده، پرسنل/بخش پیدا نشد یا خطای دیتابیس)،
        از تخصیص دستی LeaveRequestApprover. اگر هیچ‌کدام نبود خطا می‌دهد.
        """
        cur_emp_no = await self._find_supervisor_emp_no(
            employee.site_id, employee.department_id, _to_personnel_code_int(employee), mapping, site_connection
        )
        if cur_emp_no is None:
            raise LeaveRequestError(
                "نتوانستیم تأییدکننده‌ی فعال این پرسنل را (نه از زنجیره سازمانی، نه از تخصیص دستی) پیدا کنیم - "
                "لطفاً با منابع انسانی هماهنگ کنید"
            )
        return cur_emp_no

    async def _inactive_emp_nos(self, site_id: int) -> set[int]:
        """
        کدهای پرسنلیِ ترک‌کار (is_active=False) در این سایت و سایت‌های هم‌منبع — به‌جز کدی که رکورد فعالی هم دارد
        (انتقال بین سایت‌ها: رکورد سایت قبلی غیرفعال، سایت جدید فعال). docs/leave-requests.md «انتقال تأییدکننده».
        """
        site_ids = await self._same_source_site_ids(site_id)
        result = await self.db.execute(
            select(Employee.personnel_code, Employee.is_active).where(Employee.site_id.in_(site_ids))
        )
        inactive: set[int] = set()
        active: set[int] = set()
        for code, is_active in result.all():
            if code and str(code).isdigit():
                (active if is_active else inactive).add(int(code))
        return inactive - active

    async def _find_supervisor_emp_no(
        self,
        site_id: int,
        department_id: int | None,
        requester_emp_no: int | None,
        mapping,
        site_connection,
        inactive: set[int] | None = None,
    ) -> int | None:
        """
        تأییدکننده‌ی اول (سرپرست) فعال: ۱) زنجیره‌ی سازمانی کاراوب با رد کردن مدیرِ ترک‌کار (صعود به بخش بالاتر)،
        ۲) تأییدکننده‌ی دستی واحد اگر فعال باشد. None یعنی پیدا نشد.
        """
        if inactive is None:
            inactive = await self._inactive_emp_nos(site_id)
        if requester_emp_no is not None:
            try:
                cur_emp_no = await asyncio.to_thread(
                    _resolve_manager_emp_no_sync, site_connection, mapping, requester_emp_no, inactive
                )
            except Exception:
                cur_emp_no = None  # هر خطایی به Fallback می‌رسد
            if cur_emp_no is not None:
                return cur_emp_no
        approver_employee_id = await self._get_approver_employee_id(department_id)
        if approver_employee_id is None:
            return None
        approver = await self.db.get(Employee, approver_employee_id)
        if approver is None or not approver.is_active or not str(approver.personnel_code or "").isdigit():
            return None
        code = int(approver.personnel_code)
        return None if code == requester_emp_no else code

    # ---------- انتقال تأییدکننده (ترک کار / تغییر تنظیمات) — مثل وام و مساعده ----------

    async def _pending_rows_for_reassign(
        self, site_id: int, mapping, site_connection, from_emp_nos: set[int] | None
    ) -> list[dict]:
        """درخواست‌های بدون تصمیمِ پرسنل همین سایت (اختیاری: فقط پیش این تأییدکننده‌ها)."""
        q = lambda name: _quote(site_connection.db_type, name)  # noqa: E731
        where = f"{q(mapping.is_final_approved_column)} IS NULL AND {q(mapping.cur_emp_no_column)} IS NOT NULL"
        params: dict = {}
        if from_emp_nos is not None:
            codes = sorted(from_emp_nos)
            if not codes:
                return []
            where += f" AND {q(mapping.cur_emp_no_column)} IN ({', '.join(f'%(f{i})s' for i in range(len(codes)))})"
            params = {f"f{i}": c for i, c in enumerate(codes)}
        rows = await asyncio.to_thread(_select_requests_sync, site_connection, mapping, where, params)
        own, _ = await self._site_emp_scope(site_id)
        return [r for r in rows if r.get("EmpNo") in own]

    async def reassign_approvers(
        self,
        site_id: int,
        *,
        reason: str,
        from_emp_nos: set[int] | None = None,
        requester_codes: set[int] | None = None,
        old_hr_emp_no: int | None = None,
        hr_only: bool = False,
        by_user_id: int | None = None,
    ) -> dict:
        """
        درخواست‌های بدون تصمیمِ پرسنل این سایت را که پیش تأییدکننده‌ی ترک‌کار (یا from_emp_nos) مانده‌اند به تأییدکننده‌ی
        امروز منتقل می‌کند — بدون ثبت مجدد (docs/leave-requests.md «انتقال تأییدکننده»):
          - مرحله‌ی سرپرست → دوباره از زنجیره‌ی سازمانی کاراوب (مدیر ترک‌کار رد می‌شود) و بعد تأییدکننده‌ی دستی واحد؛
          - تردد فراموش‌شده در مرحله‌ی منابع انسانی → مسئول نیروی انسانی فعلی سایت.
        فقط CurEmpNo/CurSection در کاراوب عوض می‌شود؛ سابقه در leave_request_reassignments و اعلان به تأییدکننده‌ی جدید.
        بدون commit (Caller). خروجی: {"changed": تعداد، "unresolved": [درخواست‌هایی که جایگزین پیدا نشد]}.
        """
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        kara_names = await self._get_kara_names(site_id, mapping, site_connection)
        if kara_names is None:
            raise LeaveRequestError("نگاشت جدول‌های کاراوب برای این سایت کامل نیست - انتقال تأییدکننده ممکن نیست")
        inactive = await self._inactive_emp_nos(site_id)
        rows = [
            r
            for r in await self._pending_rows_for_reassign(site_id, mapping, site_connection, from_emp_nos)
            if needs_reassign(r, inactive=inactive, only_from=from_emp_nos)
            and (requester_codes is None or r.get("EmpNo") in requester_codes)
        ]
        rerouted = await lc.reroute(self,site_id,mapping,site_connection,from_emp_nos,requester_codes,
                                    hr_only,reason,by_user_id)
        if not rows:
            return {"changed": rerouted, "unresolved": []}

        forgotten_cards, hr_emp_no = await self._get_forgotten_context(site_id)
        moved_ids = None
        forgotten_ids = [r["RequestId"] for r in rows if r.get("CardNo") in forgotten_cards]
        if forgotten_ids and kara_names.can_write_moveup:
            moved_ids = await asyncio.to_thread(
                _run_kara_writeback_sync, site_connection, kara_names, kara_wb.moved_up_request_ids, forgotten_ids
            )
        hr_codes = {c for c in (hr_emp_no, old_hr_emp_no) if c is not None}

        # واحد درخواست‌دهنده‌ها (برای تأییدکننده‌ی دستی)؛ رکورد فعال مقدم است
        result = await self.db.execute(
            select(Employee.personnel_code, Employee.department_id, Employee.is_active).where(
                Employee.site_id == site_id,
                Employee.personnel_code.in_([str(r["EmpNo"]) for r in rows]),
            )
        )
        departments: dict[int, int | None] = {}
        for code, dept_id, is_active in sorted(result.all(), key=lambda x: bool(x[2])):
            if code and str(code).isdigit():
                departments[int(code)] = dept_id

        type_lookup = await self._get_type_lookup(site_id)
        supervisor_cache: dict[int, int | None] = {}
        changed = rerouted
        unresolved: list[dict] = []
        for row in rows:
            current = int(row["CurEmpNo"])
            requester = row.get("EmpNo")
            stage = reassign_stage(row, forgotten_cards=forgotten_cards, moved_ids=moved_ids, hr_codes=hr_codes)
            if hr_only and stage != "hr":
                continue
            if stage == "hr":
                target = hr_emp_no
            else:
                if requester not in supervisor_cache:
                    supervisor_cache[requester] = await self._find_supervisor_emp_no(
                        site_id, departments.get(requester), requester, mapping, site_connection, inactive
                    )
                target = supervisor_cache[requester]
            target = valid_target(current, target, requester, inactive)
            if target is None:
                unresolved.append(_normalize_row(row, type_lookup))
                continue
            try:
                moved = await lc.change(self,site_id,site_connection,mapping,row,"reassign",current,target)
            except Exception:
                logger.exception("انتقال تأییدکننده‌ی درخواست %s در کاراوب ناموفق بود", row["RequestId"])
                unresolved.append(_normalize_row(row, type_lookup))
                continue
            if not moved:
                continue  # هم‌زمان تصمیم گرفته یا منتقل شده
            changed += 1
            self.db.add(
                LeaveRequestReassignment(
                    site_id=site_id,
                    request_id=row["RequestId"],
                    from_emp_no=current,
                    to_emp_no=target,
                    reason=reason[:200],
                    by_user_id=by_user_id,
                )
            )
            if stage == "hr":
                await self._notify_hr_forgotten(site_id, target, row)
            else:
                await self._notify_approver_of_new_request(site_id, target, row)
        await self.db.flush()
        if unresolved:
            await self._attach_requester_and_approver(site_id, unresolved)
        return {"changed": changed, "unresolved": unresolved}

    async def _attach_requester_and_approver(self, site_id: int, items: list[dict]) -> None:
        info = await self._get_requester_info(site_id, [i.get("emp_no") for i in items])
        for item in items:
            requester = info.get(item.get("emp_no")) or {}
            item["requester_name"] = requester.get("name")
            item["requester_department"] = requester.get("department")
        await self._attach_approver_names(site_id, items)

    async def stuck_requests(self, site_id: int) -> list[dict]:
        """درخواست‌های بدون تصمیمِ پرسنل این سایت که پیش تأییدکننده‌ی ترک‌کار مانده‌اند (برای هشدار پنل مدیریت)."""
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        inactive = await self._inactive_emp_nos(site_id)
        if not inactive:
            return []
        rows = await self._pending_rows_for_reassign(site_id, mapping, site_connection, None)
        rows = [r for r in rows if needs_reassign(r, inactive=inactive)]
        type_lookup = await self._get_type_lookup(site_id)
        items = [_normalize_row(r, type_lookup) for r in rows]
        await self._attach_requester_and_approver(site_id, items)
        return items

    async def on_employees_left(self, employee_ids: list[int]) -> int:
        """
        Sync: پرسنلی که ترک کار کردند اگر تأییدکننده‌ی درخواست بدون تصمیمی هستند، درخواست به تأییدکننده‌ی امروز منتقل
        می‌شود (همه‌ی سایت‌هایی که ماژول مرخصی دارند؛ هر سایت در Savepoint جدا). خروجی: تعداد منتقل‌شده.
        """
        if not employee_ids:
            return 0
        result = await self.db.execute(select(Employee.personnel_code).where(Employee.id.in_(employee_ids)))
        codes = {int(c) for c in result.scalars().all() if c and str(c).isdigit()}
        if not codes:
            return 0
        total = 0
        for site_id in (await self.db.execute(select(LeaveRequestMapping.site_id))).scalars().all():
            try:
                async with self.db.begin_nested():
                    left = codes & await self._inactive_emp_nos(site_id)  # انتقال بین سایت‌ها ترک کار نیست
                    if left:
                        total += (
                            await self.reassign_approvers(site_id, reason="ترک کار تأییدکننده", from_emp_nos=left)
                        )["changed"]
            except Exception:
                logger.exception("انتقال تأییدکننده‌ی مرخصی/ماموریت سایت %s پس از ترک کار ناموفق بود", site_id)
        return total

    async def _get_hr_officer_emp_no(self, site_id: int) -> int | None:
        """ورودی: شناسه سایت. کد پرسنلی (عددی) مسئول نیروی انسانی سایت (LeaveRequestHrOfficer) را برمی‌گرداند؛ اگر تعیین نشده یا عددی نیست None."""
        # کد پرسنلی مسئول نیروی انسانی این سایت
        result = await self.db.execute(
            select(Employee.personnel_code)
            .join(LeaveRequestHrOfficer, LeaveRequestHrOfficer.employee_id == Employee.id)
            .where(LeaveRequestHrOfficer.site_id == site_id)
        )
        code = result.scalar_one_or_none()
        return int(code) if code and str(code).isdigit() else None

    async def _get_forgotten_context(self, site_id: int) -> tuple[set, int | None]:
        """ورودی: شناسه سایت. خروجی: (مجموعه Card_No های نوع‌های «تردد فراموش‌شده»، کد پرسنلی مسئول نیروی انسانی)."""
        # Card_No نوع‌های تردد فراموش‌شده - برای تشخیص این نوع از روی ردیف خام
        result = await self.db.execute(
            select(LeaveRequestType.card_no).where(
                LeaveRequestType.site_id == site_id,
                LeaveRequestType.is_forgotten_punch.is_(True),
                LeaveRequestType.card_no.is_not(None),
            )
        )
        cards = {int(c) for c in result.scalars().all()}
        return cards, await self._get_hr_officer_emp_no(site_id)

    async def _get_exit_permit_cards(self, site_id: int) -> set:
        """Card_No نوع‌های «مجوز خروج» این سایت."""
        result = await self.db.execute(
            select(LeaveRequestType.card_no).where(
                LeaveRequestType.site_id == site_id,
                LeaveRequestType.is_exit_permit.is_(True),
                LeaveRequestType.card_no.is_not(None),
            )
        )
        return {int(c) for c in result.scalars().all()}

    @staticmethod
    def _annotate_stage(items: list[dict], hr_emp_no: int | None) -> None:
        """ورودی: لیست درخواست‌های نرمال‌شده و کد پرسنلی مسئول نیروی انسانی. کلید awaiting_hr را روی هر مورد می‌گذارد (درجا): تردد فراموش‌شده‌ی در انتظار تأیید نهایی منابع انسانی."""
        # در انتظار منابع انسانی = تردد فراموش‌شده، هنوز pending و تأییدکننده فعلی همان مسئول HR
        for item in items:
            item["awaiting_hr"] = bool(
                item.get("is_forgotten_punch")
                and item.get("status") == "pending"
                and hr_emp_no is not None
                and item.get("current_approver_emp_no") == hr_emp_no
            )

    async def _submit_forgotten_punches(
        self, employee: Employee, leave_type: LeaveRequestType, punches: list, description: str
    ) -> dict:
        """
        ورودی: پرسنل، نوع درخواست (از نوع تردد فراموش‌شده)، لیست ترددها (هر کدام
        kind ورود/خروج، punch_date و time فشرده) و توضیحات.
        به‌ازای هر تردد یک ردیف درخواست جداگانه در WF_Requests ثبت می‌کند (مثل کاراوب)
        و به سرپرست اعلان می‌دهد؛ خروجی {"request_id": اولی, "request_ids": همه}.
        گردش کار: اول سرپرست تأیید می‌کند، بعد مسئول نیروی انسانی؛ در پایان تردد در کاراوب درج می‌شود.
        """
        # اعتبارسنجی ساختار ورودی: یک یا دو تردد، حداکثر یک ورود و یک خروج
        if not punches:
            raise LeaveRequestError("حداقل یکی از ترددهای ورود یا خروج را وارد کنید")
        if len(punches) > 2:
            raise LeaveRequestError("در هر درخواست حداکثر یک ورود و یک خروج قابل‌ثبت است")
        kinds = [p.kind for p in punches if p.kind]
        if any(k not in _PUNCH_LABELS for k in kinds) or len(set(kinds)) != len(kinds):
            raise LeaveRequestError("نوع تردد نامعتبر است (فقط یک ورود و یک خروج)")
        if len(punches) > 1 and len(kinds) != len(punches):
            raise LeaveRequestError("برای هر تردد فراموش‌شده باید یک درخواست جداگانه ثبت شود")

        # پیش‌نیازهای سایت: نگاشت ستون‌های نوشتن تردد در کاراوب و تعیین مسئول نیروی انسانی
        mapping, site_connection = await self._get_mapping_and_connection(employee.site_id, user_facing=True)
        kara_names = await self._get_kara_names(employee.site_id, mapping, site_connection)
        if kara_names is None or not kara_names.can_write_punch:
            raise LeaveRequestError(
                "ثبت تردد فراموش‌شده برای این سایت فعال نیست - ستون‌های تکمیلی جدول تردد و جدول کاربران "
                "باید در تنظیمات سایت نگاشت شوند"
            )
        if await self._get_hr_officer_emp_no(employee.site_id) is None:
            raise LeaveRequestError("مسئول نیروی انسانی این سایت هنوز تعیین نشده - لطفاً با منابع انسانی هماهنگ کنید")

        # اعتبارسنجی زمان هر تردد: ساعت معتبر، نه در آینده، نه قدیمی‌تر از سقف مجاز
        now = kara_wb.kara_now()
        parsed: list[tuple] = []  # (تردد، لحظه datetime، برچسب فارسی)
        for p in punches:
            hour, minute = divmod(int(p.time), 100)  # ساعت فشرده HHMM
            if not (0 <= hour <= 23 and 0 <= minute <= 59):
                raise LeaveRequestError("ساعت تردد نامعتبر است")
            moment = datetime(p.punch_date.year, p.punch_date.month, p.punch_date.day, hour, minute)
            label = _PUNCH_LABELS.get(p.kind or "", "تردد")
            if moment > now:
                raise LeaveRequestError(f"زمان {label} نمی‌تواند در آینده باشد")
            # مهلت ثبت: تنظیم همین نوع، وگرنه سقف پیش‌فرض
            if leave_type.max_past_days is not None:
                try:
                    validate_submit_window(p.punch_date, now.date(), leave_type.max_past_days, None)
                except LeaveRequestRulesError as e:
                    raise LeaveRequestError(str(e)) from e
            elif (now.date() - p.punch_date).days > FORGOTTEN_PUNCH_MAX_PAST_DAYS:
                raise LeaveRequestError(
                    f"ثبت تردد فراموش‌شده فقط تا {FORGOTTEN_PUNCH_MAX_PAST_DAYS} روز گذشته امکان‌پذیر است"
                )
            # نه قبل از شروع شیفت همان روز (پایان مهم نیست - اضافه‌کار)
            try:
                validate_forgotten_punch_time(
                    await self._shift_window(employee, kara_names, site_connection, p.punch_date),
                    await self._shift_window(employee, kara_names, site_connection, p.punch_date - timedelta(days=1)),
                    int(p.time),
                )
            except LeaveRequestRulesError as e:
                raise LeaveRequestError(str(e)) from e
            parsed.append((p, moment, label))
        # اگر هم ورود و هم خروج داده شده، ترتیب و فاصله‌شان بررسی می‌شود
        by_kind = {p.kind: moment for p, moment, _ in parsed if p.kind}
        if "in" in by_kind and "out" in by_kind:
            if by_kind["out"] <= by_kind["in"]:
                raise LeaveRequestError("زمان خروج باید بعد از زمان ورود باشد")
            if (by_kind["out"] - by_kind["in"]).total_seconds() > FORGOTTEN_PUNCH_MAX_SPAN_HOURS * 3600:
                raise LeaveRequestError(f"فاصله ورود تا خروج نمی‌تواند بیش از {FORGOTTEN_PUNCH_MAX_SPAN_HOURS} ساعت باشد")

        # جلوگیری از تکرار: همه درخواست‌های قبلی این پرسنل برای مقایسه
        emp_no = _to_personnel_code_int(employee)
        forgotten_cards, _ = await self._get_forgotten_context(employee.site_id)
        existing = await asyncio.to_thread(
            _select_requests_sync,
            site_connection,
            mapping,
            f"{_quote(site_connection.db_type, mapping.emp_no_column)} = %(emp_no)s",
            {"emp_no": emp_no},
        )
        for p, _, label in parsed:
            jalali = jdatetime.date.fromgregorian(date=p.punch_date)
            date_int = jalali_date_to_compact(jalali.year, jalali.month, jalali.day)
            # تردد با همین تاریخ و ساعت از قبل در جدول تردد کاراوب هست؟
            if await asyncio.to_thread(
                _run_kara_writeback_sync, site_connection, kara_names, kara_wb.punch_exists, emp_no, date_int, int(p.time)
            ):
                raise LeaveRequestError(f"تردد {label} در همین تاریخ و ساعت از قبل در سیستم ثبت شده است")
            # درخواست تردد فراموش‌شده‌ی فعال (در بررسی یا تأییدشده) با همین تاریخ و ساعت هست؟
            for row in existing:
                if (
                    row.get("CardNo") not in forgotten_cards
                    or row.get("IsFinalApproved") is False
                    or row.get("AcceptCode") == kara_wb.ACCEPT_CANCELLED
                ):
                    continue  # نوع دیگر، ردشده یا ابطال‌شده - مانع نیست
                row_date = row.get("StartDate")
                row_date = row_date.date() if hasattr(row_date, "date") else row_date  # datetime -> date
                if row_date == p.punch_date and row.get("StartHour") == int(p.time):
                    raise LeaveRequestError(f"برای تردد {label} در همین تاریخ و ساعت از قبل درخواست ثبت کرده‌اید")

        # تأییدکننده اول (سرپرست) و ستون‌های تکمیلی که کاراوب هنگام ثبت پر می‌کند
        cur_emp_no = await self._resolve_approver_emp_no(employee, mapping, site_connection)
        try:
            extra_columns = await asyncio.to_thread(
                _run_kara_writeback_sync, site_connection, kara_names, kara_wb.submit_extra_columns, emp_no, cur_emp_no, 0
            )
        except Exception as e:
            raise LeaveRequestError(f"خواندن اطلاعات تکمیلی از کاراوب با خطا مواجه شد: {e}") from e

        # درج یک ردیف درخواست به‌ازای هر تردد، به ترتیب زمانی
        batch=[]
        push_rows: list[dict] = []
        for p, _, label in sorted(parsed, key=lambda item: item[1]):
            jalali = jdatetime.date.fromgregorian(date=p.punch_date)
            text = (description or "").strip()
            values = {
                "emp_no": emp_no,
                "submitting_date": kara_wb.kara_now(),
                "start_date": datetime(p.punch_date.year, p.punch_date.month, p.punch_date.day),
                "end_date": None,  # تردد بازه ندارد
                "start_hour": int(p.time),  # ساعت خودِ تردد
                "end_hour": 0,  # مثل کاراوب
                "duration": 0,
                "operations_id": leave_type.operation_id if leave_type.operation_id is not None else 2,
                # ورود/خروج در خودِ جدول تردد کاراوب ذخیره نمی‌شود - برای تأییدکننده در توضیحات می‌آید
                "description": (f"{label} - {text}" if text else label) if p.kind else text,
                "cur_emp_no": cur_emp_no,
                "persian_start_date": jalali_date_to_compact(jalali.year, jalali.month, jalali.day),
                "action_id": leave_type.action_id,
                "card_no": leave_type.card_no,
                "extra_columns": extra_columns,
            }
            values["_forgotten"] = kara_names
            batch.append(values)
            push_rows.append(_row_from_values(values))
        try:
            request_ids=await lc.insert_batch(self,employee,site_connection,mapping,batch,forgotten_cards)
        except RequestConflictError as exc:
            raise LeaveRequestError(str(exc)) from exc
        except LeaveRequestError:
            raise
        except Exception as exc:
            raise LeaveRequestError("نتیجه ثبت تردد تأیید نشد. پیش از تلاش مجدد فهرست را بررسی کنید.") from exc

        # یک اعلان به سرپرست برای همه ترددهای این درخواست (زمان همه‌ی ترددها در متن)
        push_row = dict(push_rows[0]) if push_rows else {}
        push_row["RequestId"] = request_ids[0]
        if len(push_rows) > 1:
            push_row["_when"] = "، ".join(_push_when(r) for r in push_rows)
        await self._notify_approver_of_new_request(employee.site_id, cur_emp_no, push_row)
        return {
            "request_id": request_ids[0],
            "request_ids": request_ids,
            "approver_name": (await self._get_approver_names(employee.site_id, [cur_emp_no])).get(cur_emp_no),
        }

    async def submit_request(
        self,
        employee: Employee,
        leave_type_id: int,
        start_date: date,
        end_date: date | None,
        start_hour: int | None,
        end_hour: int | None,
        description: str,
        source: str | None = None,
        destination: str | None = None,
        punches: list | None = None,
    ) -> dict:
        """
        ورودی: پرسنل، شناسه نوع درخواست، تاریخ/ساعت شروع و پایان، توضیحات، مبدأ/مقصد
        (ماموریت) و لیست ترددها (تردد فراموش‌شده).
        اعتبارسنجی می‌کند، مدت را محاسبه می‌کند، تداخل با درخواست‌های قبلی را بررسی
        می‌کند، یک ردیف در WF_Requests درج می‌کند و به سرپرست اعلان می‌دهد.
        خروجی: {"request_id": شناسه ردیف جدید}.
        """
        # نوع درخواست باید فعال و متعلق به همین سایت باشد
        leave_type = await self.db.get(LeaveRequestType, leave_type_id)
        if leave_type is None or not leave_type.is_active or leave_type.site_id != employee.site_id:
            raise LeaveRequestError("نوع درخواست موردنظر یافت نشد")
        # Card_No در WF_Requests کلید خارجی به جدول Cards است و مقدار ۰ آنجا وجود ندارد -
        # به‌جای درج مقدار نامعتبر، خطای روشن تا ادمین این نوع را کامل کند
        if leave_type.card_no is None:
            raise LeaveRequestError(
                f"برای نوع «{leave_type.title}» هنوز Card_No تنظیم نشده - لطفاً از تنظیمات "
                "درخواست مرخصی/ماموریت، یک کارت از فهرست رسمی Cards برای این نوع انتخاب کنید"
            )

        # تردد فراموش‌شده گردش کار جداگانه دارد (مهلت ثبت روی تاریخ هر تردد بررسی می‌شود)
        if leave_type.is_forgotten_punch:
            return await self._submit_forgotten_punches(employee, leave_type, punches or [], description)

        # مهلت ثبت این نوع (تاریخ فرم = تاریخ شیفت، پیش از جابه‌جایی بامداد شیفت شب)
        try:
            validate_submit_window(
                start_date, kara_wb.kara_now().date(), leave_type.max_past_days, leave_type.max_future_days
            )
        except LeaveRequestRulesError as e:
            raise LeaveRequestError(str(e)) from e

        mapping, site_connection = await self._get_mapping_and_connection(employee.site_id, user_facing=True)
        cur_emp_no = await self._resolve_approver_emp_no(employee, mapping, site_connection)

        kara_names = await self._get_kara_names(employee.site_id, mapping, site_connection)

        # محاسبه مدت: ساعتی (فرمت فشرده HHMM، بدون تاریخ پایان) یا روزانه (تعداد روز).
        # محدودیت شیفت (docs/leave-requests.md): مرخصی ساعتی فقط داخل ساعت کاری همان روز؛ مجوز خروج فقط از پایان
        # شیفت همان روز به بعد. مأموریت محدود نمی‌شود و اگر شیفت پیدا نشود محدودیتی نیست.
        # شیفت شب: تاریخ انتخابی «تاریخ شیفت» است؛ درخواستی که بعد از نیمه‌شب شروع می‌شود با تاریخ تقویمی روز بعد
        # در کاراوب ثبت می‌شود (تاریخ تردد دستگاه هم همان است) و درخواست عبوری از ۰۰:۰۰ یک ردیف با EndHour < StartHour است.
        try:
            if leave_type.is_exit_permit:
                if start_hour is None:
                    raise LeaveRequestRulesError("ساعت خروج الزامی است")
                end_hour = start_hour  # مثل کاراوب: StartHour = EndHour = ساعت خروج
                window = pick_window(
                    await self._shift_window(employee, kara_names, site_connection, start_date),
                    lambda w: validate_exit_after_shift(w, start_hour),
                    prefer=lambda w: kara_day_offset(w, start_hour),  # دو شیفت قابل قبول: همان روز
                )
                start_date = start_date + timedelta(days=kara_day_offset(window, start_hour))
                duration = 0
                effective_end_date = None
            elif leave_type.is_hourly:
                if start_hour is None or end_hour is None:
                    raise LeaveRequestRulesError("ساعت شروع و پایان الزامی است")
                overnight = False
                if not leave_type.is_mission:
                    window = pick_window(
                        await self._shift_window(employee, kara_names, site_connection, start_date),
                        lambda w: validate_hourly_in_shift(w, start_hour, end_hour),
                    )
                    overnight = crosses_midnight(window, start_hour, end_hour)
                    start_date = start_date + timedelta(days=kara_day_offset(window, start_hour))
                duration = compute_hourly_duration(start_hour, end_hour, overnight=overnight)
                effective_end_date = None
            else:
                if end_date is None:
                    raise LeaveRequestRulesError("تاریخ پایان الزامی است")
                duration = compute_daily_duration(start_date, end_date)  # اعتبارسنجی بازه
                if not leave_type.is_mission:
                    duration = await self._daily_leave_days(
                        employee.site_id, employee.personnel_code, kara_names, site_connection, start_date, end_date
                    )
                effective_end_date = end_date
        except LeaveRequestRulesError as e:
            raise LeaveRequestError(str(e)) from e  # تبدیل به خطای قابل نمایش سرویس

        # نباید با درخواست در بررسی/تأییدشده‌ی قبلی هم‌پوشانی داشته باشد (مجوز خروج بازه ندارد)
        if not leave_type.is_exit_permit and kara_names is None:
            await self._ensure_no_overlap(
                site_connection, mapping, employee, start_date, effective_end_date, start_hour, end_hour
            )

        # مبدأ/مقصد: ستون‌های Source و Distination در کاراوب nvarchar(20) هستند؛ متن بلندتر خطای 8152 می‌دهد
        if leave_type.is_mission:
            source = (source or "").strip() or None
            destination = (destination or "").strip() or None
            for label, text in (("مبدأ", source), ("مقصد", destination)):
                if text and len(text) > MISSION_PLACE_MAX_LEN:
                    raise LeaveRequestError(
                        f"«{label}» حداکثر {MISSION_PLACE_MAX_LEN} حرف می‌تواند باشد (الان {len(text)} حرف است)؛ "
                        "توضیح بیشتر را در «توضیحات» بنویسید"
                    )

        # تاریخ شمسی شروع به فرمت عددی YYYYMMDD
        jalali_start = jdatetime.date.fromgregorian(date=start_date)
        persian_start_date = jalali_date_to_compact(jalali_start.year, jalali_start.month, jalali_start.day)

        # مقادیر منطقی ردیف جدید (نگاشت به ستون واقعی در _insert_request_sync)
        values = {
            "emp_no": _to_personnel_code_int(employee),
            "submitting_date": kara_wb.kara_now(),
            "start_date": datetime(start_date.year, start_date.month, start_date.day),
            "end_date": datetime(effective_end_date.year, effective_end_date.month, effective_end_date.day)
            if effective_end_date
            else None,
            "start_hour": start_hour if leave_type.is_hourly or leave_type.is_exit_permit else None,  # فقط نوع ساعتی
            "end_hour": end_hour if leave_type.is_hourly or leave_type.is_exit_permit else None,
            "duration": duration,
            "operations_id": leave_type.operation_id if leave_type.operation_id is not None else (3 if leave_type.is_mission else 5),  # پیش‌فرض: ۳ ماموریت، ۵ مرخصی
            "description": description or "",
            "cur_emp_no": cur_emp_no,  # تأییدکننده فعلی
            "persian_start_date": persian_start_date,
            "source": source if leave_type.is_mission else None,  # مبدأ/مقصد فقط برای ماموریت
            "destination": destination if leave_type.is_mission else None,
            "action_id": leave_type.action_id,
            "card_no": leave_type.card_no,  # بالاتر تضمین شد که None نیست
        }

        # ستون‌هایی که کاراوب هنگام ثبت پر می‌کند (SubmittedByEmployeeID، Requested_Time،
        # DutyTools/DutyTamin و CurSection) - فقط برای SQL Server
        if kara_names is not None:
            try:
                values["extra_columns"] = await asyncio.to_thread(
                    _run_kara_writeback_sync,
                    site_connection,
                    kara_names,
                    kara_wb.submit_extra_columns,
                    values["emp_no"],
                    cur_emp_no,
                    duration,
                )
            except Exception as e:
                raise LeaveRequestError(f"خواندن اطلاعات تکمیلی از کاراوب با خطا مواجه شد: {e}") from e

        # در کاراوب، کنترل تداخل باید در همان تراکنش درج انجام شود.
        conflict_names = kara_names
        forgotten_cards = set()
        if conflict_names is not None:
            forgotten_cards, _ = await self._get_forgotten_context(employee.site_id)
        try:
            new_request_id = await lc.insert(
                self, employee, site_connection, mapping, values,
                conflict_names=conflict_names, forgotten_cards=forgotten_cards,
            )
        except RequestConflictError as e:
            raise LeaveRequestError(str(e)) from e
        except LeaveRequestError:
            raise
        except Exception as e:
            if conflict_names is not None:
                logger.exception("کنترل تعارض یا ثبت درخواست کاراوب شکست خورد")
                raise LeaveRequestError("بررسی سوابق یا ثبت درخواست در کاراوب انجام نشد؛ لطفاً دوباره تلاش کنید یا با منابع انسانی هماهنگ کنید.") from e
            # متن خطای خام درایور/Trigger (معمولاً شامل نام ستون یا محدودیت مشکل‌دار) نمایش داده می‌شود تا قابل عیب‌یابی باشد
            raise LeaveRequestError(f"ثبت درخواست در دیتابیس منبع با خطا مواجه شد: {e}") from e

        # اطلاع‌رسانی به تأییدکننده در پس‌زمینه - خطای Push هرگز ثبت درخواست را متوقف نمی‌کند
        await self._notify_approver_of_new_request(employee.site_id, cur_emp_no,
                                                   {**_row_from_values(values), "RequestId": new_request_id})

        return {
            "request_id": new_request_id,
            "approver_name": (await self._get_approver_names(employee.site_id, [cur_emp_no])).get(cur_emp_no),
        }

    async def _daily_leave_days(
        self, site_id: int, emp_code, kara_names: KaraNames | None, site_connection: SiteConnection, start: date, end: date
    ) -> int:
        """
        مدت مرخصی روزانه = روزهای کاری بازه (تصمیم ۱۴۰۵/۰۸/۱۳): تعطیلات تقویم رسمی سایت و روز غیرکاری شیفت فرد (جمعه،
        شیفت تعطیل) حساب نمی‌شوند. مرخصی‌ای که فقط روز تعطیل دارد ثبت می‌شود با مدت ۰. ماموریت همان روز تقویمی است.
        اگر خواندن تقویم/شیفت از کاراوب ممکن نباشد: جمعه‌ها کم می‌شوند.
        """
        days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
        holidays: set[date] = set()
        attendance = (
            await self.db.execute(select(AttendanceMapping).where(AttendanceMapping.site_id == site_id))
        ).scalar_one_or_none()
        if attendance is not None:
            from app.services.monthly_attendance_service import _fetch_holidays_sync

            branch = await site_branch.get_site_branch_value(self.db, site_id)
            months: dict[tuple[int, int], list[date]] = {}
            for d in days:
                j = jdatetime.date.fromgregorian(date=d)
                months.setdefault((j.year, j.month), []).append(d)
            for (jy, jm), month_days in months.items():
                try:
                    off = await asyncio.to_thread(_fetch_holidays_sync, site_connection, attendance, jy, jm, branch)
                except Exception:
                    logger.warning("خواندن تقویم تعطیلات %s/%s ناموفق بود", jy, jm, exc_info=True)
                    off = set()
                holidays |= {d for d in month_days if jdatetime.date.fromgregorian(date=d).day in off}
        working: list[bool] | None = None
        if kara_names is not None and str(emp_code or "").isdigit():
            try:
                working = await asyncio.to_thread(
                    _run_kara_writeback_sync, site_connection, kara_names, kara_wb.working_days_sync, int(emp_code), days
                )
            except Exception:
                logger.warning("خواندن شیفت‌های %s برای مدت مرخصی ناموفق بود", emp_code, exc_info=True)
        if working is None:
            working = [d.weekday() != 4 for d in days]  # جمعه
        return sum(1 for d, w in zip(days, working) if w and d not in holidays)

    async def _shift_window(
        self, employee: Employee, kara_names: KaraNames | None, site_connection: SiteConnection, day: date
    ) -> dict | None:
        """بازه‌ی شیفت پرسنل در یک روز از کاراوب (kara_wb.shift_window_sync)؛ None یعنی نامعلوم = بدون محدودیت."""
        if kara_names is None or not str(employee.personnel_code or "").isdigit():
            return None
        try:
            return await asyncio.to_thread(
                _run_kara_writeback_sync,
                site_connection,
                kara_names,
                kara_wb.shift_window_sync,
                int(employee.personnel_code),
                day,
            )
        except Exception:
            logger.warning("خواندن شیفت %s برای %s از کاراوب ناموفق بود", employee.personnel_code, day, exc_info=True)
            return None

    async def shift_window_for(self, employee: Employee, day: date) -> dict:
        """
        برای فرم درخواست: بازه‌ی شیفت پرسنل در یک روز و متن راهنما.
        خروجی: {"found": bool, "off_day": bool, "start": HHMM|None, "end": HHMM|None (شیفت شب: ساعت بامداد روز بعد),
        "crosses_midnight": bool, "label": str|None}.
        """
        window = None
        try:
            mapping, site_connection = await self._get_mapping_and_connection(employee.site_id, user_facing=True)
            kara_names = await self._get_kara_names(employee.site_id, mapping, site_connection)
            window = await self._shift_window(employee, kara_names, site_connection, day)
        except LeaveRequestError:
            window = None
        if window is None:
            return {"found": False, "off_day": False, "start": None, "end": None, "crosses_midnight": False, "label": None}
        # روز با دو بازه‌ی قابل قبول (کارکرد روزانه‌ی قدیمی + تقویم گروه شیفت جدید): بازه‌ی کاری اول در start/end و
        # همه‌ی بازه‌ها در windows؛ فرم ساعت‌های مجاز را از اجتماع آن‌ها می‌سازد.
        options = window_options(window)
        working = [w for w in options if not w.get("off_day")]
        windows = [
            {"start": w["start"], "end": w["end"] % 2400, "crosses_midnight": bool(w.get("crosses_midnight"))}
            for w in working
        ]
        if not working:
            return {
                "found": True, "off_day": True, "start": None, "end": None, "crosses_midnight": False,
                "label": "این روز طبق شیفت شما روز کاری نیست", "windows": [],
            }
        first = windows[0]
        return {
            "found": True,
            "off_day": False,
            **first,
            "label": window_label(working[0]),
            "windows": windows,
        }

    async def apply_pending_hourly_all(self, lookback_days: int = PENDING_APPLY_LOOKBACK_DAYS) -> int:
        """
        Job زمان‌بندی‌شده (هر ۱۰ دقیقه): مرخصی/ماموریت‌های ساعتیِ تأییدشده‌ای که هنوز به ترددی وصل نشده‌اند (AcceptCode=8)
        و تاریخشان در lookback_days روز اخیر است، دوباره با تلرانس سایت بررسی و در صورت پیدا شدن تردد اعمال می‌شوند —
        مثل کاراوب که تأییدِ قبل از خروج را بعد از ثبت تردد اعمال می‌کند. هر درخواست در تراکنش جدا. خروجی: تعداد اعمال‌شده.
        """
        mappings = (await self.db.execute(select(LeaveRequestMapping))).scalars().all()
        since = datetime.combine(date.today() - timedelta(days=lookback_days), datetime.min.time())
        applied = 0
        for site_mapping in mappings:
            site_id = site_mapping.site_id
            try:
                mapping, site_connection = await self._get_mapping_and_connection(site_id)
                kara_names = await self._get_kara_names(site_id, mapping, site_connection)
                if kara_names is None or not kara_names.can_write_hourly or not kara_names.has("wf_requests", "accept_code"):
                    continue
                q = lambda name: _quote(site_connection.db_type, name)  # noqa: E731
                where = (
                    f"{q(mapping.is_final_approved_column)} = 1 "
                    f"AND {q(kara_names.raw('wf_requests', 'accept_code'))} = %(accept)s "
                    f"AND {q(mapping.start_hour_column)} IS NOT NULL AND {q(mapping.start_date_column)} >= %(since)s"
                )
                rows = await asyncio.to_thread(
                    _select_requests_sync,
                    site_connection,
                    mapping,
                    where,
                    {"accept": kara_wb.ACCEPT_APPROVED_NOT_APPLIED, "since": since},
                )
                forgotten_cards, _ = await self._get_forgotten_context(site_id)
                exit_cards = await self._get_exit_permit_cards(site_id)
            except Exception:
                logger.warning("بررسی درخواست‌های ساعتیِ اعمال‌نشده‌ی سایت %s ناموفق بود", site_id, exc_info=True)
                continue
            for row in rows:
                if row.get("CardNo") in forgotten_cards or row.get("CardNo") in exit_cards:
                    continue
                try:
                    receipt = await lc.locked(self,site_id,row["RequestId"],site_connection,mapping,row)
                    if receipt.effect["kind"] == "waiting":
                        proof = await asyncio.to_thread(_apply_pending_kara_hourly_checked,site_connection,
                            kara_names,row,mapping.application_id_value,forgotten_cards,receipt,await lc.restored_proofs(self.db,receipt,delayed=True))
                        if proof:
                            receipt.stamp,receipt.effect = proof
                            applied += 1
                    await lc.persist(self.db)
                except LeaveRequestError:
                    await self.db.commit()
                except Exception:
                    await self.db.rollback()
                    logger.warning("اعمال بعدی درخواست ساعتی ناموفق بود", exc_info=True)
        return applied

    async def _push_vars(self, type_site_id: int, row: dict, note: str | None = None) -> dict:
        """
        متغیرهای متن اعلان یک درخواست (ردیف کاراوب): type = عنوان نوع در پرتال، name = نام درخواست‌دهنده،
        when = تاریخ/ساعت، note = نظر تأییدکننده با برچسب (اگر هست). هیچ‌وقت خطا نمی‌دهد.
        """
        values = {"type": "مرخصی/ماموریت", "name": "", "when": "", "note": ""}
        try:
            lookup = await self._get_type_lookup(type_site_id)
            matched = lookup.get((row.get("OperationsID"), row.get("ActionId"), row.get("CardNo")))
            if matched is None:  # ActionId/OperationsID ثبت‌شده در خودِ کاراوب ممکن است فرق کند؛ کارت کافی است
                matched = next((v for k, v in lookup.items() if k[2] is not None and k[2] == row.get("CardNo")), None)
            if matched:
                values["type"] = matched[1]
            emp_no = row.get("EmpNo")
            if emp_no is not None:
                values["name"] = (await self._get_approver_names(type_site_id, [emp_no])).get(int(emp_no), "")
            values["when"] = row.get("_when") or _push_when(row)
        except Exception:  # noqa: BLE001 - اعلان نباید عملیات اصلی را متوقف کند
            logger.warning("ساخت متغیرهای اعلان درخواست %s ناموفق بود", row.get("RequestId"), exc_info=True)
        if (note or "").strip():
            values["note"] = f"\nنظر تأییدکننده: {note.strip()}"
        return values

    async def _notify_approver_of_new_request(self, site_id: int, cur_emp_no: int, row: dict | None = None) -> None:
        """ورودی: سایت، کد پرسنلی تأییدکننده و ردیف درخواست. اعلان Push «درخواست … در انتظار تصمیم شما» (به جانشین فعالش هم)."""
        values = await self._push_vars(site_id, row or {})
        body = await notification_templates.render(self.db, site_id, "leave.approver_new", **values)
        for emp_no in await self._with_substitute(site_id, cur_emp_no):
            await _schedule_push(site_id, emp_no, "/leave-requests?tab=pending", body,
                                 request_id=(row or {}).get("RequestId"), kind="approver_pending")

    async def _notify_hr_forgotten(self, site_id: int, hr_emp_no: int, row: dict, type_site_id: int | None = None) -> None:
        """اعلان «تردد فراموش‌شده‌ی تأییدشده توسط سرپرست در انتظار شما» به مسئول نیروی انسانی (و جانشینش)."""
        values = await self._push_vars(type_site_id or site_id, row)
        body = await notification_templates.render(self.db, site_id, "leave.hr_forgotten_pending", **values)
        for emp_no in await self._with_substitute(site_id, hr_emp_no):
            await _schedule_push(site_id, emp_no, "/leave-requests?tab=pending", body,
                                 request_id=row.get("RequestId"), kind="hr_pending")

    async def _with_substitute(self, site_id: int, emp_no: int | None) -> list[int]:
        """تأییدکننده و (اگر دارد) جانشین فعالش در کاراوب — برای اعلان."""
        if emp_no is None:
            return []
        substitute = (await active_substitute_codes(self.db, site_id)).get(emp_no)
        return [emp_no] + ([substitute] if substitute is not None and substitute != emp_no else [])

    async def _notify_requester_of_forgotten_punch(
        self, site_id: int, emp_no: int, stage: str, row: dict | None = None, note: str | None = None,
        type_site_id: int | None = None,
    ) -> None:
        """ورودی: سایت، کد پرسنلی درخواست‌دهنده، مرحله (supervisor / approved / rejected) و ردیف. اعلان Push مرحله‌ی تردد فراموش‌شده."""
        values = await self._push_vars(type_site_id or site_id, row or {}, note if stage == "rejected" else None)
        await _schedule_push(
            site_id,
            emp_no,
            "/leave-requests?tab=my-requests",
            await notification_templates.render(self.db, site_id, f"leave.forgotten_{stage}", **values),
            request_id=(row or {}).get("RequestId"), kind=f"forgotten_{stage}",
        )

    async def _notify_requester_of_decision(
        self, site_id: int, emp_no: int, approved: bool, row: dict | None = None, note: str | None = None,
        type_site_id: int | None = None,
    ) -> None:
        """ورودی: سایت، کد پرسنلی درخواست‌دهنده، تصمیم و ردیف. اعلان Push «درخواست «نوع» شما برای … تأیید/رد شد»."""
        values = await self._push_vars(type_site_id or site_id, row or {}, None if approved else note)
        key = "leave.requester_approved" if approved else "leave.requester_rejected"
        if approved and (row or {}).get("AcceptCode") == 8:
            key = "leave.waiting"
        await _schedule_push(
            site_id,
            emp_no,
            "/leave-requests?tab=my-requests",
            await notification_templates.render(self.db, site_id, key, **values),
            request_id=(row or {}).get("RequestId"), kind="approved" if approved else "rejected",
        )

    # ---------- خواندن/نمایش ----------

    async def _get_type_lookup(self, site_id: int) -> dict:
        """
        ورودی: شناسه سایت. دیکشنری {(OperationsID, ActionId, Card_No): (شناسه نوع، عنوان، تردد فراموش‌شده؟، مجوز خروج؟)}
        برای همه نوع‌های این سایت برمی‌گرداند. چون WF_Requests شناسه نوع پورتال را ذخیره
        نمی‌کند، تطبیق این سه ستون تنها راه بازشناسی نوع یک درخواست موجود است.
        """
        # همه نوع‌های درخواست این سایت (فعال و غیرفعال، تا درخواست‌های قدیمی هم بازشناسی شوند)
        result = await self.db.execute(select(LeaveRequestType).where(LeaveRequestType.site_id == site_id))
        types = result.scalars().all()
        return {
            (t.operation_id, t.action_id, t.card_no): (t.id, t.title, t.is_forgotten_punch, t.is_exit_permit) for t in types
        }

    async def _get_requester_info(self, site_id: int, emp_nos: list) -> dict:
        """
        ورودی: شناسه سایت و لیست کدهای پرسنلی (Emp_No خام). دیکشنری
        {کد پرسنلی: {"name": نام کامل, "department": نام واحد}} را از جدول پرسنل پورتال برمی‌گرداند.
        """
        emp_no_strings = [str(e) for e in emp_nos if e is not None]  # personnel_code رشته است
        if not emp_no_strings:
            return {}
        # پرسنل این سایت با این کدها، همراه با واحدشان
        result = await self.db.execute(
            select(Employee)
            .options(selectinload(Employee.department))
            .where(Employee.site_id == site_id, Employee.personnel_code.in_(emp_no_strings))
        )
        employees = result.scalars().all()
        return {
            int(e.personnel_code): {
                "name": f"{e.first_name} {e.last_name}",
                "department": e.department.name if e.department else None,
            }
            for e in employees
            if e.personnel_code.isdigit()  # کد غیرعددی با Emp_No کاراوب تطبیق ندارد
        }

    async def _get_approver_names(self, site_id: int, emp_nos: list) -> dict:
        """
        ورودی: سایت درخواست‌دهنده و کدهای پرسنلی تأییدکننده‌ها. {کد پرسنلی: نام کامل} برمی‌گرداند (فقط نام؛ کد پرسنلی
        به پرسنل نمایش داده نمی‌شود). اول پرسنل همان سایت، سپس سایر سایت‌ها (تأییدکننده‌ی بین‌سایتی).
        """
        codes = {int(e) for e in emp_nos if e is not None and str(e).isdigit() and int(e) > 0}
        if not codes:
            return {}
        result = await self.db.execute(
            select(Employee).where(Employee.site_id.in_(await self._same_source_site_ids(site_id)),
                                   Employee.personnel_code.in_([str(c) for c in codes]))
        )
        names: dict[int, str] = {}
        # پرسنل همان سایت مقدم است (کد تکراری در سایت دیگر جایگزینش نمی‌شود)
        for e in sorted(result.scalars().all(), key=lambda e: e.site_id != site_id):
            if e.personnel_code.isdigit():
                names.setdefault(int(e.personnel_code), f"{e.first_name} {e.last_name}".strip())
        return names

    async def _attach_approver_names(self, site_id: int, items: list[dict]) -> None:
        """نام تأییدکننده‌ی فعلی و تصمیم‌گیرنده را (درجا) روی درخواست‌ها می‌گذارد."""
        names = await self._get_approver_names(
            site_id,
            [i.get("current_approver_emp_no") for i in items] + [i.get("approved_by_emp_no") for i in items],
        )
        substitutes = await active_substitute_codes(self.db, site_id)
        pending_subs = [
            substitutes.get(i.get("current_approver_emp_no")) for i in items if i.get("status") == "pending"
        ]
        if any(pending_subs):
            names.update(await self._get_approver_names(site_id, [c for c in pending_subs if c]))
        for item in items:
            item["current_approver_name"] = names.get(item.get("current_approver_emp_no"))
            item["approved_by_name"] = names.get(item.get("approved_by_emp_no"))
            sub = substitutes.get(item.get("current_approver_emp_no")) if item.get("status") == "pending" else None
            # درخواست خودِ جانشین را جانشین تأیید نمی‌کند، پس برای او نام جانشین نمایش داده نمی‌شود
            item["current_approver_substitute_name"] = names.get(sub) if sub and sub != item.get("emp_no") else None

    async def _ensure_no_overlap(
        self,
        site_connection,
        mapping: LeaveRequestMapping,
        employee: Employee,
        start_date: date,
        end_date: date | None,
        start_hour: int | None,
        end_hour: int | None,
    ) -> None:
        """
        ورودی: اتصال، نگاشت، پرسنل و تاریخ/ساعت شروع و پایان درخواست جدید.
        اگر با یکی از درخواست‌های «در حال بررسی» یا «تأییدشده»ی همین فرد هم‌پوشانی
        داشته باشد خطا می‌دهد؛ درخواست ردشده/ابطال‌شده مانع نیست.
        ساعتی: همان روز و هم‌پوشانی بازه ساعت‌ها؛ روزانه: هم‌پوشانی بازه روزها؛
        یک ساعتی و یک روزانه در همان روز هم تداخل محسوب می‌شوند.
        """
        # همه درخواست‌های قبلی این پرسنل
        emp_no = _to_personnel_code_int(employee)
        col = _quote(site_connection.db_type, mapping.emp_no_column)
        rows = await asyncio.to_thread(
            _select_requests_sync, site_connection, mapping, f"{col} = %(emp_no)s", {"emp_no": emp_no}
        )
        new_start = start_date
        new_end = end_date or start_date  # ساعتی: همان یک روز
        new_overnight = start_hour is not None and end_hour is not None and end_hour < start_hour
        if new_overnight:
            new_end = start_date + timedelta(days=1)  # عبور از نیمه‌شب: بامداد روز بعد هم جزو بازه است
        forgotten_cards, _ = await self._get_forgotten_context(employee.site_id)

        # مقایسه بازه درخواست جدید با هر درخواست فعال قبلی
        for row in rows:
            if row.get("IsFinalApproved") is False or row.get("AcceptCode") == kara_wb.ACCEPT_CANCELLED:
                continue  # ردشده یا ابطال‌شده - مانع نیست
            if row.get("CardNo") in forgotten_cards:
                continue  # تردد فراموش‌شده بازه زمانی ندارد - با مرخصی/ماموریت تداخل نمی‌کند
            if kara_wb.is_exit_permit(row):
                continue  # مجوز خروج فقط یک ساعت خروج است - با مرخصی/ماموریت تداخل نمی‌کند
            existing_start_raw = row.get("StartDate")
            if not existing_start_raw:
                continue
            existing_start = existing_start_raw.date() if hasattr(existing_start_raw, "date") else existing_start_raw  # datetime -> date
            existing_end_raw = row.get("EndDate")
            existing_end = (  # بدون تاریخ پایان (ساعتی) = همان روز شروع
                (existing_end_raw.date() if hasattr(existing_end_raw, "date") else existing_end_raw)
                if existing_end_raw
                else existing_start
            )
            existing_start_hour = row.get("StartHour")
            existing_end_hour = row.get("EndHour")
            if (
                existing_start_hour is not None
                and existing_end_hour is not None
                and not existing_end_raw
                and existing_end_hour < existing_start_hour
            ):
                existing_end = existing_start + timedelta(days=1)  # درخواست قبلیِ عبوری از نیمه‌شب
            if new_end < existing_start or new_start > existing_end:
                continue  # هیچ روز مشترکی ندارند

            # اگر هر دو ساعتی‌اند، فقط وقتی تداخل است که بازه ساعت‌ها هم بریده شوند (روی محور دقیقه‌ی مطلق، تا
            # بازه‌های عبوری از نیمه‌شب و بامداد روز بعد هم درست مقایسه شوند)
            if start_hour is not None and existing_start_hour is not None:
                if existing_end_hour is None or end_hour is None:
                    raise LeaveRequestError("برای همین بازه زمانی از قبل درخواستی ثبت کرده‌اید")
                new_a, new_b = _absolute_minutes(start_date, start_hour, end_hour)
                old_a, old_b = _absolute_minutes(existing_start, existing_start_hour, existing_end_hour)
                if new_b <= old_a or new_a >= old_b:
                    continue  # بازه ساعت‌ها جدا هستند
            # روز مشترک دارند و (حداقل یکی روزانه است یا ساعت‌ها هم‌پوشانی دارند)
            raise LeaveRequestError("برای همین بازه زمانی از قبل درخواستی ثبت کرده‌اید")

    async def get_pending_count_for_approver(self, approver_employee: Employee) -> int:
        """Count pending actions without loading/normalizing the entire approver cartable."""
        try:
            mapping, conn = await self._get_mapping_and_connection(approver_employee.site_id, user_facing=True)
            cur_emp_no = _to_personnel_code_int(approver_employee)
            substitutes = await active_substitute_codes(self.db, approver_employee.site_id)
            codes = list(dict.fromkeys([cur_emp_no, *sorted(managers_of_substitute(cur_emp_no, substitutes))]))
            rows = await asyncio.to_thread(_select_pending_assignments_sync, conn, mapping, codes)
            extra = 0
            if getattr(conn,"db_type",None) == DbType.mssql:
                rows,extra = await lc.count_rows(self,approver_employee,rows)
            return _count_actionable_pending(rows, cur_emp_no, substitutes) + extra
        except LeaveRequestError:
            # Keep the previous semantics for sites without a configured leave module.
            return 0

    async def delete_request(self, request_id: int, employee: Employee) -> None:
        """
        ورودی: شناسه درخواست و پرسنل. درخواست را حذف می‌کند - فقط اگر متعلق به
        خودِ همین فرد باشد و هنوز تصمیم‌گیری نشده باشد (IsFinalApproved هنوز NULL)؛
        در غیر این صورت خطا می‌دهد.
        """
        # خواندن ردیف درخواست
        mapping, site_connection = await self._get_mapping_and_connection(employee.site_id, user_facing=True)
        request_id_col = _quote(site_connection.db_type, mapping.request_id_column)
        rows = await asyncio.to_thread(
            _select_requests_sync,
            site_connection,
            mapping,
            f"{request_id_col} = %(request_id)s",
            {"request_id": request_id},
        )
        if not rows:
            raise LeaveRequestError("درخواست موردنظر یافت نشد")
        request_row = rows[0]
        # بررسی مالکیت و وضعیت
        emp_no = _to_personnel_code_int(employee)
        if request_row.get("EmpNo") != emp_no:
            raise LeaveRequestError("شما مجاز به حذف این درخواست نیستید")
        if request_row.get("IsFinalApproved") is not None:
            raise LeaveRequestError("این درخواست قبلاً تصمیم‌گیری شده - دیگر قابل‌حذف نیست")
        if site_connection.db_type == DbType.mssql:
            rec = await lc.locked(self,employee.site_id,request_id,site_connection,mapping,request_row)
            if rec.employee_id != employee.id:
                raise LeaveRequestError("مالکیت درخواست تأیید نشد.")
            await lc.change(self,employee.site_id,site_connection,mapping,request_row,"delete")
            return
        # اول ردیف‌های وابسته (مثلاً ردیف ارجاع و نظر سرپرستِ یک تردد فراموش‌شده‌ی
        # هنوز در بررسی) حذف می‌شوند، وگرنه کلید خارجی جلوی حذف درخواست را می‌گیرد
        await asyncio.to_thread(_delete_dependent_rows_sync, site_connection, mapping, request_id)
        await asyncio.to_thread(_delete_request_sync, site_connection, mapping, request_id)

    async def admin_delete_request(self, site_id: int, request_id: int, include_unknown: bool = False, *, user=None, expected=None) -> None:
        """
        ورودی: شناسه سایت، شناسه درخواست و include_unknown (مجوز سراسری: درخواست کد ناشناخته هم مجاز).
        حذف مدیریتی (مجوز leave_requests.manage):
        فقط درخواست پرتال با رسید معتبر و کنترل وضعیت کارکرد قابل حذف است.
        """
        # خواندن ردیف درخواست
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        request_id_col = _quote(site_connection.db_type, mapping.request_id_column)
        rows = await asyncio.to_thread(
            _select_requests_sync,
            site_connection,
            mapping,
            f"{request_id_col} = %(request_id)s",
            {"request_id": request_id},
        )
        if not rows:
            raise LeaveRequestError("درخواست موردنظر یافت نشد")
        await self._ensure_request_in_site(site_id, rows[0], include_unknown)

        if site_connection.db_type == DbType.mssql:
            from app.services import leave_removal
            if not user or len(rows)!=1 or not expected or expected!=lc.stamp(rows[0]):
                raise LeaveRequestError("درخواست تغییر کرده است. فهرست را تازه کنید.")
            n=await self._get_kara_names(site_id,mapping,site_connection)
            try:
                rec=await leave_removal.admin_receipt(self,site_id,site_connection,mapping,n,rows[0])
                await leave_removal.apply(self,site_connection,n,rec,user)
            except RequestConflictError as exc:
                raise LeaveRequestError(str(exc)) from exc
            except LeaveRequestError:
                raise
            except Exception as exc:
                raise LeaveRequestError("حذف درخواست تأیید نشد. پیش از تکرار فهرست را تازه کنید.") from exc
            return

        # اول وابسته‌ها، بعد خودِ درخواست (کلیدهای خارجی NO_ACTION)
        await asyncio.to_thread(_delete_dependent_rows_sync, site_connection, mapping, request_id)
        await asyncio.to_thread(_delete_request_sync, site_connection, mapping, request_id)

    async def list_my_requests(self, employee: Employee, *, request_id: int | None = None) -> list[dict]:
        """ورودی: پرسنل. همه درخواست‌های خودِ او را (جدیدترین اول) به‌صورت نرمال‌شده، با نظر واقعی تأییدکننده و پرچم awaiting_hr برمی‌گرداند."""
        # درخواست‌های این پرسنل از WF_Requests
        mapping, site_connection = await self._get_mapping_and_connection(employee.site_id, user_facing=True)
        emp_no = _to_personnel_code_int(employee)
        col = _quote(site_connection.db_type, mapping.emp_no_column)
        where_sql = f"{col} = %(emp_no)s"
        params = {"emp_no": emp_no}
        if request_id is not None:
            where_sql += f" AND {_quote(site_connection.db_type, mapping.request_id_column)} = %(request_id)s"
            params["request_id"] = request_id
        rows = await asyncio.to_thread(
            _select_requests_sync, site_connection, mapping, where_sql, params
        )
        # نرمال‌سازی و تکمیل با نوع، نظر واقعی و مرحله
        type_lookup = await self._get_type_lookup(employee.site_id)
        if site_connection.db_type==DbType.mssql:
            from app.services import leave_removal
            rows=await leave_removal.visible(self,[employee.site_id],rows)
        await leave_effects.enrich(self,employee.site_id,site_connection,mapping,rows)
        normalized = [_normalize_row(row, type_lookup) for row in rows]
        await self._apply_real_reviews(site_connection, mapping, normalized)
        self._annotate_stage(normalized, await self._get_hr_officer_emp_no(employee.site_id))
        await self._attach_approver_names(employee.site_id, normalized)
        if site_connection.db_type == DbType.mssql:
            await lc.annotate(self,employee,site_connection,mapping,rows,normalized)
        return normalized

    async def _apply_real_reviews(self, site_connection, mapping, normalized: list[dict]) -> None:
        """
        ورودی: اتصال، نگاشت و لیست درخواست‌های نرمال‌شده. مقدار manager_idea
        درخواست‌های تصمیم‌گرفته‌شده را (درجا) با آخرین نظر واقعی از WF_Reviews جایگزین می‌کند.
        اگر جدول نگاشت نشده یا نظری ثبت نشده باشد، مقدار خام ManagerIdea دست‌نخورده می‌ماند.
        """
        # فقط درخواست‌های تصمیم‌گرفته‌شده نظر دارند
        request_ids = [item["request_id"] for item in normalized if item.get("status") != "pending"]
        if not request_ids:
            return
        reviews = await asyncio.to_thread(_select_latest_reviews_sync, site_connection, mapping, request_ids)
        # جایگزینی نظر خام با نظر واقعی، هرجا که وجود دارد
        for item in normalized:
            real_comment = reviews.get(item["request_id"])
            if real_comment is not None:
                item["manager_idea"] = real_comment

    async def is_configured_approver(self, employee: Employee) -> bool:
        """تأییدکننده فعلی حتی وقتی هیچ درخواست معلقی ندارد."""
        from app.services.my_staff_service import is_supervisor

        hr = await self.db.scalar(select(LeaveRequestHrOfficer.id)
                                  .where(LeaveRequestHrOfficer.employee_id == employee.id).limit(1))
        if hr is not None:
            return True
        from sqlalchemy import cast
        from sqlalchemy.dialects.postgresql import JSONB
        if await self.db.scalar(select(lc.Receipt.request_id).where(
            lc.Receipt.site_id.in_(await self._same_source_site_ids(employee.site_id)),
            lc.Receipt.employee_id != employee.id,
            lc.Receipt.history[0]["stage"].as_string()!="edited",
            cast(lc.Receipt.history,JSONB).contains([{"actor":employee.id}])).limit(1)) is not None:
            return True
        substitutes = await active_substitute_codes(self.db, employee.site_id)
        return bool(managers_of_substitute(_to_personnel_code_int(employee), substitutes)) or await is_supervisor(self.db, employee)

    async def list_pending_for_approver(self, approver_employee: Employee, *, request_id: int | None = None) -> list[dict]:
        """ورودی: پرسنل تأییدکننده. درخواست‌های در انتظار تصمیم او (CurEmpNo = او و بدون تصمیم) را نرمال‌شده، با نام/واحد درخواست‌دهنده و پرچم awaiting_hr برمی‌گرداند."""
        # درخواست‌هایی که تأییدکننده فعلی‌شان این فرد است و هنوز تصمیم ندارند
        mapping, site_connection = await self._get_mapping_and_connection(approver_employee.site_id, user_facing=True)
        cur_emp_no = _to_personnel_code_int(approver_employee)
        cur_col = _quote(site_connection.db_type, mapping.cur_emp_no_column)
        approved_col = _quote(site_connection.db_type, mapping.is_final_approved_column)
        # جانشین فعال: درخواست‌های مدیرانی که این فرد جانشینشان است هم در کارتابلش می‌آید (مثل کاراوب)
        substitutes = await active_substitute_codes(self.db, approver_employee.site_id)
        acting_for = sorted(managers_of_substitute(cur_emp_no, substitutes))
        codes = [cur_emp_no] + acting_for
        placeholders = ", ".join(f"%(c{i})s" for i in range(len(codes)))
        where_sql = f"{cur_col} IN ({placeholders}) AND {approved_col} IS NULL"
        params = {f"c{i}": c for i, c in enumerate(codes)}
        if request_id is not None:
            where_sql += f" AND {_quote(site_connection.db_type, mapping.request_id_column)} = %(request_id)s"
            params["request_id"] = request_id
        rows = await asyncio.to_thread(
            _select_requests_sync, site_connection, mapping, where_sql, params
        )
        # درخواست خودِ جانشین پیش مدیرش در کارتابل خودش نمی‌آید
        rows = [r for r in rows if can_act_on(cur_emp_no, r.get("CurEmpNo"), r.get("EmpNo"), substitutes)]
        if site_connection.db_type == DbType.mssql:
            rows,_ = await lc.count_rows(self,approver_employee,rows)
            rows.extend(await lc.inbox(self,approver_employee,request_id))
        # نرمال‌سازی با نام/واحد/نوع از سایت خودِ درخواست‌دهنده (ممکن است سایت دیگری هم‌منبع باشد)
        normalized = await self._normalize_for_approver(approver_employee, rows)
        await self._annotate_stage_by_requester_site(normalized, approver_employee.site_id)
        if acting_for:
            names = await self._get_approver_names(approver_employee.site_id, acting_for)
            for item in normalized:
                if item.get("current_approver_emp_no") != cur_emp_no:
                    item["as_substitute_for_name"] = names.get(item.get("current_approver_emp_no")) or "مدیر"
        for row,item in zip(rows,normalized):
            lc.decorate(row,item)
        return normalized

    async def _same_source_site_ids(self, site_id: int) -> list[int]:
        """
        شناسه‌ی این سایت و همه‌ی سایت‌هایی که به همان دیتابیس منبع وصل‌اند (این سایت اول).
        کارتابل تأییدکننده از همان دیتابیس خوانده می‌شود، پس درخواست‌دهنده ممکن است در یکی از این سایت‌ها باشد.
        """
        from app.sync_engine.sync_service import SyncService  # جلوگیری از import حلقه‌ای

        own = (await self.db.execute(select(SiteConnection).where(SiteConnection.site_id == site_id))).scalar_one_or_none()
        if own is None:
            return [site_id]
        others = (await self.db.execute(select(SiteConnection).where(SiteConnection.site_id != site_id))).scalars().all()
        return [site_id] + [c.site_id for c in others if SyncService.same_source(own, c)]

    async def _normalize_for_approver(self, approver_employee: Employee, rows: list[dict]) -> list[dict]:
        """
        ردیف‌های خام کارتابل تأییدکننده را نرمال می‌کند و نام، واحد و سایت درخواست‌دهنده را اضافه می‌کند.
        درخواست‌دهنده اول در سایت تأییدکننده و بعد در سایت‌های هم‌منبع جست‌وجو می‌شود؛ عنوان نوع درخواست
        از نوع‌های سایت خودِ درخواست‌دهنده خوانده می‌شود. خروجی: لیست dict با کلید requester_site_id.
        """
        site_ids = await self._same_source_site_ids(approver_employee.site_id)
        emp_nos = [str(row.get("EmpNo")) for row in rows if row.get("EmpNo") is not None]
        info_by_code: dict[int, dict] = {}
        if emp_nos:
            result = await self.db.execute(
                select(Employee)
                .options(selectinload(Employee.department))
                .where(Employee.site_id.in_(site_ids), Employee.personnel_code.in_(emp_nos))
            )
            # ترتیب اولویت: سایت تأییدکننده، سپس بقیه به ترتیب site_ids
            rank = {sid: i for i, sid in enumerate(site_ids)}
            for e in sorted(result.scalars().all(), key=lambda x: rank.get(x.site_id, 99)):
                if not e.personnel_code.isdigit():
                    continue
                info_by_code.setdefault(
                    int(e.personnel_code),
                    {
                        "name": f"{e.first_name} {e.last_name}",
                        "department": e.department.name if e.department else None,
                        "site_id": e.site_id,
                    },
                )
        type_lookups: dict[int, dict] = {}  # site_id -> نگاشت نوع‌های همان سایت (کش در همین فراخوانی)
        items = []
        for row in rows:
            emp_no = row.get("EmpNo")
            info = info_by_code.get(int(emp_no)) if isinstance(emp_no, int) or str(emp_no).isdigit() else None
            info = info or {}
            requester_site = info.get("site_id", approver_employee.site_id)
            if requester_site not in type_lookups:
                type_lookups[requester_site] = await self._get_type_lookup(requester_site)
            item = _normalize_row(row, type_lookups[requester_site])
            item["requester_name"] = info.get("name")
            item["requester_department"] = info.get("department")
            item["requester_site_id"] = requester_site
            items.append(item)
        return items

    async def _requester_site_id(self, site_id: int, emp_no) -> int:
        """
        سایت پرتالِ درخواست‌دهنده را از روی Emp_No پیدا می‌کند: اول همین سایت، بعد سایت‌های هم‌منبع.
        اگر پیدا نشد همان site_id برمی‌گردد.
        """
        if emp_no is None:
            return site_id
        site_ids = await self._same_source_site_ids(site_id)
        result = await self.db.execute(
            select(Employee.site_id).where(Employee.site_id.in_(site_ids), Employee.personnel_code == str(emp_no))
        )
        found = {row[0] for row in result.all()}
        if site_id in found or not found:
            return site_id
        return next(sid for sid in site_ids if sid in found)

    async def _annotate_stage_by_requester_site(self, items: list[dict], default_site_id: int) -> None:
        """پرچم awaiting_hr را برای هر درخواست با مسئول نیروی انسانیِ سایت خودِ درخواست‌دهنده تعیین می‌کند (درجا)."""
        by_site: dict[int, list[dict]] = {}
        for item in items:
            by_site.setdefault(item.get("requester_site_id") or default_site_id, []).append(item)
        for site_id, group in by_site.items():
            self._annotate_stage(group, await self._get_hr_officer_emp_no(site_id))

    async def list_decided_by_approver(
        self, approver_employee: Employee, page: int = 0, page_size: int = 10
    ) -> dict:
        """
        ورودی: پرسنل تأییدکننده، شماره صفحه (از صفر) و اندازه صفحه (۱ تا ۱۰۰).
        سوابق درخواست‌هایی که این فرد قبلاً تأیید/رد کرده (به‌علاوه تردد فراموش‌شده‌هایی
        که به منابع انسانی ارجاع داده) را جدیدترین اول و صفحه‌بندی‌شده برمی‌گرداند.
        خروجی: {"items": لیست نرمال‌شده صفحه, "total": تعداد کل}.
        """
        # درخواست‌هایی که تصمیم نهایی‌شان توسط این فرد ثبت شده
        mapping, site_connection = await self._get_mapping_and_connection(approver_employee.site_id, user_facing=True)
        approver_emp_no = _to_personnel_code_int(approver_employee)
        approver_col = _quote(site_connection.db_type, mapping.approval_by_manager_column)
        approved_col = _quote(site_connection.db_type, mapping.is_final_approved_column)
        where_sql = f"{approver_col} = %(approver)s AND {approved_col} IS NOT NULL"
        rows = await asyncio.to_thread(
            _select_requests_sync, site_connection, mapping, where_sql, {"approver": approver_emp_no}
        )
        # تردد فراموش‌شده‌هایی که این فرد به‌عنوان سرپرست تأیید و به مسئول
        # نیروی انسانی ارجاع داده (تصمیم نهایی با او نبوده) - از WF_MoveUp
        kara_names = await self._get_kara_names(approver_employee.site_id, mapping, site_connection)
        if kara_names is not None and kara_names.can_write_moveup:
            try:
                moved_ids = await asyncio.to_thread(
                    _run_kara_writeback_sync, site_connection, kara_names, kara_wb.request_ids_moved_by, approver_emp_no
                )
            except Exception:
                logger.exception("خواندن ارجاع‌های کاراوب با خطا مواجه شد")
                moved_ids = []  # خطای خواندن ارجاع‌ها فهرست اصلی را از کار نمی‌اندازد
            # فقط آن‌هایی که قبلاً در فهرست نیستند اضافه می‌شوند
            known = {r.get("RequestId") for r in rows}
            moved_ids = [rid for rid in moved_ids if rid not in known]
            if moved_ids:
                id_col = _quote(site_connection.db_type, mapping.request_id_column)
                placeholders = ", ".join(f"%(m{i})s" for i in range(len(moved_ids)))
                rows += await asyncio.to_thread(
                    _select_requests_sync,
                    site_connection,
                    mapping,
                    f"{id_col} IN ({placeholders})",
                    {f"m{i}": rid for i, rid in enumerate(moved_ids)},
                )
        if kara_names is not None:
            from app.services import leave_removal
            rows=await leave_removal.visible(self,await self._same_source_site_ids(approver_employee.site_id),rows)
            rows.extend(await lc.inbox(self,approver_employee,history=True))
        # مرتب‌سازی: جدیدترین تصمیم (یا ثبت) اول
        rows.sort(
            key=lambda r: (r.get("ApprovalDate") or r.get("SubmittingDate") or datetime.min, r.get("RequestId") or 0),
            reverse=True,
        )
        # صفحه‌بندی در حافظه
        total = len(rows)
        page = max(page, 0)
        page_size = min(max(page_size, 1), 100)
        page_rows = rows[page * page_size : (page + 1) * page_size]

        # نرمال‌سازی فقط ردیف‌های همین صفحه، با نام/واحد/نوع از سایت خودِ درخواست‌دهنده
        await leave_effects.enrich(self,approver_employee.site_id,site_connection,mapping,page_rows)
        items = await self._normalize_for_approver(approver_employee, page_rows)
        await self._apply_real_reviews(site_connection, mapping, items)
        await self._annotate_stage_by_requester_site(items, approver_employee.site_id)
        for row,item in zip(page_rows,items):
            lc.decorate(row,item)
        return {"items": items, "total": total}

    async def _site_emp_scope(self, site_id: int) -> tuple[set[int], set[int]]:
        """
        کدهای پرسنلی (Emp_No عددی) پرسنل این سایت در پرتال (فعال و غیرفعال، تا سوابق ترک‌کارها بماند) و
        کدهای پرسنلی که در سایت‌های دیگر پرتال ثبت‌اند. وقتی چند سایت یک دیتابیس کاراوب مشترک دارند، WF_Requests
        درخواست‌های همه را دارد؛ گزارش/ویرایش/حذف مدیریتی هر سایت فقط باید به پرسنل خودش برسد.
        """
        result = await self.db.execute(select(Employee.site_id, Employee.personnel_code))
        own: set[int] = set()
        others: set[int] = set()
        for emp_site_id, code in result.all():
            if not code or not str(code).isdigit():
                continue
            (own if emp_site_id == site_id else others).add(int(code))
        return own, others - own

    @staticmethod
    def _request_in_site_scope(emp_no, own: set[int], others: set[int], include_unknown: bool) -> bool:
        """درخواست مال این سایت است (پرسنل همین سایت)، یا کدش در هیچ سایت پرتال نیست و بیننده مجوز سراسری دارد."""
        if emp_no in own:
            return True
        return include_unknown and emp_no not in others

    async def _ensure_request_in_site(self, site_id: int, request_row: dict, include_unknown: bool) -> None:
        """برای ویرایش/حذف مدیریتی: اگر درخواست متعلق به پرسنل سایت دیگری باشد LeaveRequestError می‌دهد."""
        own, others = await self._site_emp_scope(site_id)
        if not self._request_in_site_scope(request_row.get("EmpNo"), own, others, include_unknown):
            raise LeaveRequestError("این درخواست متعلق به پرسنل سایت دیگری است و از این سایت قابل تغییر نیست")

    @staticmethod
    def _build_report_where(
        conn: SiteConnection,
        mapping: LeaveRequestMapping,
        own_emp_nos: set[int],
        other_emp_nos: set[int],
        include_unknown: bool,
        date_from: date | None,
        date_to: date | None,
        status_filter: str | None,
        type_id_filter: int | None,
        type_lookup: dict,
    ) -> tuple[str, dict]:
        """
        شرط WHERE گزارش مدیریتی را می‌سازد (بدون فیلتر شعبه که _select_requests_sync خودش اضافه می‌کند).
        - محدوده‌ی سایت: EmpNo IN (پرسنل این سایت)؛ با مجوز سراسری: EmpNo NOT IN (پرسنل سایت‌های دیگر) تا کدهای ناشناخته هم بیایند.
          کدها عدد صحیح‌اند و مستقیم در SQL نوشته می‌شوند (محدودیت ۲۱۰۰ پارامتر SQL Server).
        - بازه‌ی تاریخ: هم‌پوشانی [StartDate, COALESCE(EndDate, StartDate)] با بازه‌ی فیلتر (تاریخ تا = پایان روز).
        - وضعیت: pending/approved/rejected/cancelled از IsFinalApproved و AcceptCode (ابطال فقط اگر ستون نگاشت شده باشد).
        - نوع: سه‌تایی (OperationsID, ActionId, Card_No) نوع انتخاب‌شده؛ نوع ناشناخته → شرط همیشه نادرست.
        """
        q = lambda name: _quote(conn.db_type, name)  # noqa: E731
        names = KaraNames(mapping)
        conditions: list[str] = []
        params: dict = {}

        emp_col = q(mapping.emp_no_column)
        if include_unknown:
            if other_emp_nos:
                conditions.append(f"{emp_col} NOT IN ({', '.join(str(int(e)) for e in sorted(other_emp_nos))})")
        else:
            if not own_emp_nos:
                return "1 = 0", {}
            conditions.append(f"{emp_col} IN ({', '.join(str(int(e)) for e in sorted(own_emp_nos))})")

        start_col = q(mapping.start_date_column)
        end_col = f"COALESCE({q(mapping.end_date_column)}, {start_col})"
        if date_from is not None:
            conditions.append(f"{end_col} >= %(rpt_from)s")
            params["rpt_from"] = datetime.combine(date_from, datetime.min.time())
        if date_to is not None:
            conditions.append(f"{start_col} < %(rpt_to)s")
            params["rpt_to"] = datetime.combine(date_to, datetime.min.time()) + timedelta(days=1)

        approved_col = q(mapping.is_final_approved_column)
        accept_col = q(names.raw("wf_requests", "accept_code")) if names.has("wf_requests", "accept_code") else None
        not_cancelled = f"({accept_col} IS NULL OR {accept_col} <> {int(kara_wb.ACCEPT_CANCELLED)})" if accept_col else "1 = 1"
        if status_filter == "pending":
            conditions.append(f"{approved_col} IS NULL AND {not_cancelled}")
        elif status_filter == "approved":
            conditions.append(f"{approved_col} = 1 AND {not_cancelled}")
        elif status_filter == "rejected":
            conditions.append(f"{approved_col} = 0 AND {not_cancelled}")
        elif status_filter == "cancelled":
            conditions.append(f"{accept_col} = {int(kara_wb.ACCEPT_CANCELLED)}" if accept_col else "1 = 0")

        if type_id_filter is not None:
            match = next((key for key, val in type_lookup.items() if val[0] == type_id_filter), None)
            if match is None:
                return "1 = 0", {}
            operation_id, action_id, card_no = match
            parts = [f"{q(mapping.operations_id_column)} = %(rpt_op)s", f"{q(mapping.card_no_column)} = %(rpt_card)s"]
            params.update({"rpt_op": operation_id, "rpt_card": card_no})
            if mapping.action_id_column:
                if action_id is None:
                    parts.append(f"{q(mapping.action_id_column)} IS NULL")
                else:
                    parts.append(f"{q(mapping.action_id_column)} = %(rpt_action)s")
                    params["rpt_action"] = action_id
            conditions.append(" AND ".join(parts))

        return (" AND ".join(f"({c})" for c in conditions) if conditions else "1 = 1"), params

    async def list_all_for_site(
        self,
        site_id: int,
        allowed_type_ids: list | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        status_filter: str | None = None,
        type_id_filter: int | None = None,
        department_filter: str | None = None,
        include_unknown: bool = False,
    ) -> list[dict]:
        """
        ورودی: شناسه سایت، لیست نوع‌های مجاز (None = همه) و فیلترهای گزارشی
        (بازه تاریخی، وضعیت، نوع، نام واحد). include_unknown: درخواست‌های کد پرسنلی‌ای که در هیچ سایت پرتال
        نیست هم بیاید (فقط برای مجوز سراسری/superuser).
        درخواست‌های سایت (= پرسنل همین سایت در پرتال) را می‌خواند، در حافظه فیلتر می‌کند و نرمال‌شده با
        نام/واحد درخواست‌دهنده برمی‌گرداند. برای مجوز leave_requests.view/manage
        یا مجوز محدود به نوع (LeaveRequestTypeViewer، از طریق allowed_type_ids).
        بازه تاریخی بر اساس تاریخ خودِ مرخصی/ماموریت است، نه تاریخ ثبت.
        """
        # فیلترها تا جای ممکن در SQL اعمال می‌شوند (قبلاً کل WF_Requests خوانده و در پایتون فیلتر می‌شد):
        # محدوده‌ی پرسنل سایت، بازه‌ی تاریخ، وضعیت و نوع؛ فیلتر واحد (نام واحد پرتال) همچنان در پایتون است.
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        own_emp_nos, other_emp_nos = await self._site_emp_scope(site_id)
        type_lookup = await self._get_type_lookup(site_id)
        where_sql, params = self._build_report_where(
            site_connection, mapping, own_emp_nos, other_emp_nos, include_unknown,
            date_from, date_to, status_filter, type_id_filter, type_lookup,
        )
        rows = await asyncio.to_thread(_select_requests_sync, site_connection, mapping, where_sql, params)
        # ایمنی: همان قاعده‌ی محدوده‌ی سایت در پایتون هم اعمال می‌شود (اگر کد پرسنلی غیرعددی یا SQL ناقص بود)
        rows = [row for row in rows if self._request_in_site_scope(row.get("EmpNo"), own_emp_nos, other_emp_nos, include_unknown)]

        requester_info = await self._get_requester_info(site_id, [row.get("EmpNo") for row in rows])
        normalized = []
        owned = {}
        if site_connection.db_type==DbType.mssql:
            from app.services import leave_removal
            rows=await leave_removal.visible(self,[site_id],rows)
        await leave_effects.enrich(self,site_id,site_connection,mapping,rows)
        if site_connection.db_type == DbType.mssql:
            owned = {r.request_id:r for r in await self.db.scalars(select(lc.Receipt).where(
                lc.Receipt.site_id == site_id,lc.Receipt.source == lc.source(site_connection,mapping)))}
        # نرمال‌سازی و اعمال فیلترها روی هر ردیف
        for row in rows:
            item = _normalize_row(row, type_lookup)
            if site_connection.db_type == DbType.mssql:
                rec = owned.get(row["RequestId"])
                item["protected_workflow"] = True
                item["edit_stamp"]=lc.stamp(row)
                item["can_edit"]=bool((rec and rec.stamp==lc.stamp(row) and not rec.reviewer_id and rec.effect["kind"] not in ("closed","cancelled","deleted"))
                                      or (not rec and lc.legacy_kind(row)))
                item["can_resolve"]=bool(item["can_edit"] and row.get("IsFinalApproved") and row.get("AcceptCode")==0)
                item["can_delete"] = True
                if rec and rec.stamp == lc.stamp(row) and rec.history:
                    item["cancellation_stage"] = rec.history[-1]["stage"]
            # محدودیت مجوز به نوع‌های خاص
            if allowed_type_ids is not None and item["type_id"] not in allowed_type_ids:
                continue
            if type_id_filter is not None and item["type_id"] != type_id_filter:
                continue
            if status_filter and item["status"] != status_filter:
                continue
            # فیلتر بازه تاریخی: بازه درخواست باید با بازه فیلتر هم‌پوشانی داشته باشد
            if date_from or date_to:
                item_start = item["start_date"]
                if item_start is None:
                    continue
                item_start = item_start.date() if hasattr(item_start, "date") else item_start  # datetime -> date
                item_end = item["end_date"] or item["start_date"]  # ساعتی: همان یک روز
                item_end = item_end.date() if hasattr(item_end, "date") else item_end
                if date_to and item_start > date_to:
                    continue
                if date_from and item_end < date_from:
                    continue
            # فیلتر واحد بر اساس واحد فعلی پرسنل در پورتال
            info = requester_info.get(item["emp_no"], {})
            if department_filter and info.get("department") != department_filter:
                continue
            item["requester_name"] = info.get("name")
            item["requester_department"] = info.get("department")
            normalized.append(item)
        await self._apply_real_reviews(site_connection, mapping, normalized)
        self._annotate_stage(normalized, await self._get_hr_officer_emp_no(site_id))
        await self._attach_approver_names(site_id, normalized)  # تأییدکننده زیر وضعیت در پنل ادمین
        return normalized

    async def _list_lookup(
        self, site_id: int, table_name: str | None, id_column: str | None, desc_column: str | None
    ) -> list[dict]:
        """
        ورودی: شناسه سایت و نام جدول مرجع/ستون شناسه/ستون عنوان (از نگاشت).
        ردیف‌های یک جدول مرجع ساده (شناسه + عنوان) را به‌صورت [{"lookup_id", "title"}] برمی‌گرداند.
        اگر نام جدول خالی باشد (تنظیم نشده)، فهرست خالی - نه خطا.
        """
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        if not table_name:
            return []
        rows = await asyncio.to_thread(_select_lookup_sync, site_connection, table_name, id_column, desc_column)
        # ردیف‌های بدون شناسه حذف می‌شوند
        return [
            {"lookup_id": row.get("LookupId"), "title": row.get("LookupTitle")}
            for row in rows
            if row.get("LookupId") is not None
        ]

    async def list_action_lookup(self, site_id: int) -> list[dict]:
        """ورودی: شناسه سایت. فهرست رسمی WF_Action را به‌صورت [{"action_id", "title"}] برمی‌گرداند - برای پنل ادمین هنگام ساخت «نوع درخواست» جدید."""
        mapping, _ = await self._get_mapping_and_connection(site_id)
        items = await self._list_lookup(
            site_id, mapping.action_lookup_table_name, mapping.action_lookup_id_column, mapping.action_lookup_desc_column
        )
        return [{"action_id": item["lookup_id"], "title": item["title"]} for item in items]

    async def list_operation_lookup(self, site_id: int) -> list[dict]:
        """ورودی: شناسه سایت. فهرست رسمی WF_OperationTypes را به‌صورت [{"operation_id", "title"}] برمی‌گرداند."""
        mapping, _ = await self._get_mapping_and_connection(site_id)
        items = await self._list_lookup(
            site_id,
            mapping.operation_lookup_table_name,
            mapping.operation_lookup_id_column,
            mapping.operation_lookup_desc_column,
        )
        return [{"operation_id": item["lookup_id"], "title": item["title"]} for item in items]

    async def list_card_lookup(self, site_id: int) -> list[dict]:
        """
        ورودی: شناسه سایت. فهرست رسمی Cards را به‌صورت [{"card_no", "title", "action_id"}]
        برمی‌گرداند. برخلاف دو Lookup دیگر، از _select_card_lookup_sync اختصاصی استفاده
        می‌کند تا ActionId مرتبط با هر کارت هم برگردد (ActionId همیشه از کارت مشتق می‌شود).
        اگر جدول Cards نگاشت نشده باشد، فهرست خالی.
        """
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        if not mapping.card_lookup_table_name:
            return []
        rows = await asyncio.to_thread(_select_card_lookup_sync, site_connection, mapping)
        # ردیف‌های بدون شناسه حذف می‌شوند
        return [
            {"card_no": row.get("LookupId"), "title": row.get("LookupTitle"), "action_id": row.get("LinkedActionId")}
            for row in rows
            if row.get("LookupId") is not None
        ]

    # ---------- تصمیم‌گیری (تأییدکننده) ----------

    async def decide_request(
        self, site_id: int, request_id: int, approver_employee: Employee, approved: bool, manager_idea: str
    ) -> int | None:
        """
        ورودی: سایت، شناسه درخواست، پرسنل تأییدکننده، تصمیم (تأیید/رد) و نظر.
        تصمیم را روی WF_Requests ثبت می‌کند، در صورت تأیید اثرش را در کارکرد کاراوب
        اعمال می‌کند، نظر را در WF_Reviews می‌نویسد و به درخواست‌دهنده اعلان می‌دهد.
        تردد فراموش‌شده: تأیید سرپرست نهایی نیست و درخواست به مسئول نیروی انسانی ارجاع می‌شود.
        """
        # خواندن ردیف درخواست
        mapping, site_connection = await self._get_mapping_and_connection(site_id, user_facing=True)
        request_id_col = _quote(site_connection.db_type, mapping.request_id_column)
        rows = await asyncio.to_thread(
            _select_requests_sync,
            site_connection,
            mapping,
            f"{request_id_col} = %(request_id)s",
            {"request_id": request_id},
        )
        if not rows:
            raise LeaveRequestError("درخواست موردنظر یافت نشد")
        request_row = rows[0]

        # فقط تأییدکننده فعلی (یا جانشین فعالش در کاراوب) و فقط روی درخواست بدون تصمیم
        approver_emp_no = _to_personnel_code_int(approver_employee)
        acting_for = request_row.get("CurEmpNo")  # درخواست پیش همین شخص می‌ماند؛ تصمیم‌گیرنده در ApprovalBy ثبت می‌شود
        if acting_for != approver_emp_no and not can_act_on(
            approver_emp_no,
            acting_for,
            request_row.get("EmpNo"),
            await active_substitute_codes(self.db, approver_employee.site_id),
        ):
            raise LeaveRequestError("شما مجاز به تصمیم‌گیری روی این درخواست نیستید")
        if request_row.get("IsFinalApproved") is not None:
            raise LeaveRequestError("این درخواست قبلاً تصمیم‌گیری شده است")

        # سایت خودِ درخواست‌دهنده (ممکن است سایت هم‌منبع دیگری باشد): مسئول نیروی انسانی،
        # کارت‌های تردد فراموش‌شده و اعلان‌ها از همان سایت خوانده می‌شوند
        requester = await unique_source_employee(self.db, site_id, request_row.get("EmpNo"))
        requester_site_id = requester.site_id if requester else await self._requester_site_id(site_id, request_row.get("EmpNo"))
        if requester_site_id != site_id:
            # Switch only after validating the approver. Re-read under the requester's
            # branch filter and verify the same pending row before any write.
            source_map, source_conn = await self._get_mapping_and_connection(requester_site_id, user_facing=True)
            if (mapping.table_name != source_map.table_name or
                    mapping.request_id_column != source_map.request_id_column):
                raise LeaveRequestError("نگاشت درخواست در دو سایت یکسان نیست.")
            source_rows = await asyncio.to_thread(
                _select_requests_sync, source_conn, source_map,
                f"{_quote(source_conn.db_type, source_map.request_id_column)} = %(request_id)s",
                {"request_id": request_id})
            if len(source_rows) != 1 or any(source_rows[0].get(k) != request_row.get(k)
                    for k in ("RequestId", "EmpNo", "CurEmpNo", "IsFinalApproved", "CardNo",
                              "StartDate", "EndDate", "StartHour", "EndHour", "Duration", "OperationsID")):
                raise LeaveRequestError("درخواست در شعبهٔ درخواست‌دهنده تأیید نشد. کارتابل را تازه کنید.")
            mapping, site_connection, site_id = source_map, source_conn, requester_site_id
            request_row = source_rows[0]

        # تردد فراموش‌شده: تأیید سرپرست نهایی نیست - درخواست به مسئول نیروی انسانی
        # ارجاع می‌شود و فقط تأیید او تردد را در کاراوب درج می‌کند. رد در هر مرحله نهایی است.
        forgotten_cards, hr_emp_no = await self._get_forgotten_context(requester_site_id)
        is_forgotten = request_row.get("CardNo") in forgotten_cards
        kara_names = await self._get_kara_names(site_id, mapping, site_connection)
        receipt = None
        if kara_names is not None:
            receipt = await lc.locked(self,site_id,request_id,site_connection,mapping,request_row)
            if (not requester or requester.id != receipt.employee_id or requester.id == approver_employee.id
                    or not approver_employee.is_active or not approver_employee.is_enabled
                    or await unique_source_employee(self.db,site_id,approver_emp_no) != approver_employee):
                raise LeaveRequestError("مالک یا تأییدکننده معتبر نیست.")
        if is_forgotten and approved:
            if hr_emp_no is None:
                raise LeaveRequestError("مسئول نیروی انسانی این سایت تعیین نشده - تأیید تردد فراموش‌شده ممکن نیست")
            if hr_emp_no in await self._inactive_emp_nos(requester_site_id):
                raise LeaveRequestError(
                    "مسئول نیروی انسانیِ تعیین‌شده برای این سایت ترک کار کرده است - "
                    "لطفاً منابع انسانی مسئول جدید را در تنظیمات مرخصی/ماموریت تعیین کند"
                )
            if kara_names is None or not kara_names.can_write_punch:
                raise LeaveRequestError("ستون‌های لازم جدول تردد برای ثبت تردد فراموش‌شده در تنظیمات سایت نگاشت نشده‌اند")
            # اگر تأییدکننده (یا کسی که جانشینش تصمیم می‌گیرد) خودِ مسئول HR است یا مسئول HR خودش درخواست‌دهنده است،
            # تأیید فعلی نهایی است
            if approver_emp_no != hr_emp_no and acting_for != hr_emp_no and request_row.get("EmpNo") != hr_emp_no:
                # ارجاع به مسئول نیروی انسانی (CurEmpNo عوض می‌شود و ردیف WF_MoveUp ثبت می‌شود)
                await lc.change(self,site_id,site_connection,mapping,request_row,"route",
                                approver_emp_no,hr_emp_no,manager_idea)
                # اعلان به درخواست‌دهنده (مرحله سرپرست) و به مسئول نیروی انسانی
                if request_row.get("EmpNo") is not None:
                    await self._notify_requester_of_forgotten_punch(
                        requester_site_id, request_row["EmpNo"], "supervisor", request_row, type_site_id=site_id
                    )
                await self._notify_hr_forgotten(requester_site_id, hr_emp_no, request_row, type_site_id=site_id)
                return  # تصمیم نهایی هنوز ثبت نمی‌شود

        # ثبت تصمیم نهایی روی WF_Requests. ManagerIdea عمداً خالی نوشته می‌شود (مثل
        # کاراوب) - نظر واقعی فقط در WF_Reviews.Description است تا دو منبع حقیقت واگرا نشوند.
        updates = {
            mapping.is_final_approved_column: approved,
            mapping.approval_by_manager_column: approver_emp_no,
            mapping.approval_date_column: kara_wb.kara_now(),
            mapping.manager_idea_column: "",
        }
        if kara_names is not None:
            try:
                receipt.stamp, receipt.effect = await asyncio.to_thread(
                    _decide_kara_ordinary_sync, site_connection, mapping, kara_names,
                    request_row, updates, approver_emp_no, approved, forgotten_cards, receipt, manager_idea, await lc.restored_proofs(self.db,receipt),
                )
                request_row["AcceptCode"] = 8 if receipt.effect["kind"] == "waiting" else 0
            except RequestConflictError as e:
                raise LeaveRequestError(str(e)) from e
            except Exception as e:
                logger.exception("تصمیم یا اعمال کارکرد درخواست %s شکست خورد", request_id)
                raise LeaveRequestError("نتیجهٔ ثبت تصمیم تأیید نشد. پیش از تکرار، وضعیت کاراوب را بررسی کنید.") from e
        else:
            await asyncio.to_thread(_update_request_sync, site_connection, mapping, request_id, updates)

        # ثبت نظر تأییدکننده در WF_Reviews (فقط اگر متنی نوشته باشد - مثل کاراوب).
        # ReviewType برای تأیید و رد یکسان است؛ تصمیم واقعی فقط در IsFinalApproved ذخیره می‌شود.
        review_type = mapping.wf_reviews_approved_type_value
        if not receipt and review_type is not None and (manager_idea or "").strip():
            await asyncio.to_thread(
                _insert_review_sync,
                site_connection,
                mapping,
                request_id,
                approver_emp_no,
                manager_idea or "",
                review_type,
            )

        # اطلاع‌رسانی به درخواست‌دهنده در پس‌زمینه - خطای Push تصمیم را متوقف نمی‌کند
        if receipt:
            await lc.queue_decision(self,receipt,request_row,approved,is_forgotten,manager_idea)
            await lc.persist(self.db)
            return request_row.get("AcceptCode") if approved else None
        try:
            requester_emp_no = request_row.get("EmpNo")
            if requester_emp_no is not None:
                if is_forgotten:
                    await self._notify_requester_of_forgotten_punch(
                        requester_site_id, requester_emp_no, "approved" if approved else "rejected", request_row,
                        manager_idea, type_site_id=site_id,
                    )
                else:
                    await self._notify_requester_of_decision(
                        requester_site_id, requester_emp_no, approved, request_row, manager_idea, type_site_id=site_id
                    )

        except Exception:
            logger.warning("اعلان تصمیم ثبت‌شده آماده نشد", exc_info=True)
        return request_row.get("AcceptCode") if approved else None

    # ---------- ویرایش مدیریتی (فقط leave_requests.manage) ----------

    async def admin_update_request(
        self, site_id: int, request_id: int, updates: dict, include_unknown: bool = False, user=None
    ) -> None:
        """
        ورودی: سایت، شناسه درخواست و دیکشنری updates با کلیدهای مجاز: is_final_approved،
        start_date، end_date، start_hour، end_hour، leave_type_id، manager_idea، description.
        ویرایش مدیریتی (مجوز leave_requests.manage): ستون‌های داده‌شده را در WF_Requests
        به‌روز می‌کند، اثر قبلی در کارکرد کاراوب را برمی‌دارد و اثر جدید را اعمال می‌کند،
        و نظر تأییدکننده را در WF_Reviews می‌نویسد.

        «مدت» مستقیماً ویرایش نمی‌شود: اگر هر دو ساعت شروع/پایان داده شوند، از رویشان
        (فرمت HHMM) و اگر هر دو تاریخ داده شوند، از رویشان (تعداد روز) محاسبه می‌شود -
        همان قانون submit_request.
        leave_type_id ستون مستقیم نیست: نوع موردنظر پیدا شده و سه ستون
        OperationsID / ActionId / Card_No از روی آن به‌روز می‌شوند.
        """
        # خواندن ردیف فعلی درخواست
        mapping, site_connection = await self._get_mapping_and_connection(site_id)
        request_id_col = _quote(site_connection.db_type, mapping.request_id_column)
        current_rows = await asyncio.to_thread(
            _select_requests_sync,
            site_connection,
            mapping,
            f"{request_id_col} = %(request_id)s",
            {"request_id": request_id},
        )
        if not current_rows:
            raise LeaveRequestError("درخواست موردنظر یافت نشد")
        await self._ensure_request_in_site(site_id, current_rows[0], include_unknown)
        forgotten_cards, _ = await self._get_forgotten_context(site_id)
        updates = dict(updates)  # کپی، چون پایین تغییر می‌کند
        reason=(updates.pop("reason",None) or "").strip()
        resolve=updates.pop("resolve_discrepancy",False)
        expected=updates.pop("expected_stamp",None)
        original=current_rows[0]
        if site_connection.db_type==DbType.mssql:
            if resolve and updates:
                raise LeaveRequestError("رفع مغایرت باید جداگانه انجام شود.")
            if not resolve and not updates:
                raise LeaveRequestError("تغییری انتخاب نشده است.")
            if "start_date" in updates and not updates["start_date"]:
                raise LeaveRequestError("تاریخ شروع الزامی است.")
            if ("start_hour" in updates or "end_hour" in updates) and original.get("StartHour") is None:
                raise LeaveRequestError("تغییر روزانه به ساعتی نیازمند درخواست جدید است.")
            if original.get("StartHour") is not None and "end_date" in updates:
                raise LeaveRequestError("درخواست ساعتی تاریخ پایان جداگانه ندارد.")
            if original.get("StartHour") is not None and ("start_hour" in updates or "end_hour" in updates):
                hours = [("start_hour","StartHour")]
                if original["CardNo"] not in forgotten_cards and not kara_wb.is_exit_permit(original):
                    hours.append(("end_hour","EndHour"))
                for key,alias in hours:
                    updates.setdefault(key,original.get(alias))
                    if updates[key] is None or not 0<=updates[key]<=2359 or updates[key]%100>=60:
                        raise LeaveRequestError("ساعت نامعتبر است.")
            if original.get("StartHour") is None and ("start_date" in updates or "end_date" in updates):
                updates.setdefault("start_date",original["StartDate"])
                updates.setdefault("end_date",original.get("EndDate"))
                updates["end_date"]=updates["end_date"] or updates["start_date"]
        # Card_No نهایی درخواست (اگر نوع عوض می‌شود، Card_No نوع جدید) برای تشخیص تردد فراموش‌شده
        target_card = current_rows[0].get("CardNo")
        if updates.get("leave_type_id") is not None:
            new_type = await self.db.get(LeaveRequestType, updates["leave_type_id"])
            if new_type is not None:
                if site_connection.db_type==DbType.mssql and (
                    bool(new_type.is_hourly or new_type.is_exit_permit or new_type.is_forgotten_punch)!=(original["StartHour"] is not None)
                    or bool(new_type.is_forgotten_punch)!=(original["CardNo"] in forgotten_cards)
                    or bool(new_type.is_exit_permit)!=kara_wb.is_exit_permit(original)):
                    raise LeaveRequestError("نوع جدید باید با ساختار زمانی و گردش تأیید درخواست سازگار باشد.")
                target_card = new_type.card_no
        exit_cards = await self._get_exit_permit_cards(site_id)
        if site_connection.db_type==DbType.mssql and "leave_type_id" in updates and original["StartHour"] is None:
            updates.setdefault("start_date",original["StartDate"])
            updates.setdefault("end_date",original["EndDate"] or original["StartDate"])
        if target_card in exit_cards and target_card not in forgotten_cards:
            # مجوز خروج: فقط یک ساعت (StartHour = EndHour) و مدت ۰
            updates.pop("end_date", None)
            if "start_hour" in updates:
                updates["end_hour"] = updates["start_hour"]
            else:
                updates.pop("end_hour", None)
        if target_card in forgotten_cards:
            # تردد فراموش‌شده بازه ندارد: فقط تاریخ و ساعت خودِ تردد (مثل کاراوب)
            updates.pop("end_date", None)
            if "start_hour" in updates:
                updates["end_hour"] = 0
            else:
                updates.pop("end_hour", None)
        # نگاشت کلیدهای منطقی به ستون واقعی WF_Requests
        column_updates: dict = {}
        key_to_column = {
            "is_final_approved": mapping.is_final_approved_column,
            "start_date": mapping.start_date_column,
            "end_date": mapping.end_date_column,
            "start_hour": mapping.start_hour_column,
            "end_hour": mapping.end_hour_column,
            "description": mapping.description_column,
        }
        for key, column in key_to_column.items():
            if key in updates:
                column_updates[column] = updates[key]

        # محاسبه خودکار مدت از روی ساعت‌ها (HHMM) یا تاریخ‌ها (تعداد روز)
        try:
            if target_card in forgotten_cards or target_card in exit_cards:
                pass  # مدت همیشه '0'
            elif updates.get("start_hour") is not None and updates.get("end_hour") is not None:
                column_updates[mapping.duration_column] = str(
                    # ویرایش مدیریتی: پایانِ کوچک‌تر از شروع یعنی عبور از نیمه‌شب (مثل کاراوب)
                    compute_hourly_duration(
                        updates["start_hour"], updates["end_hour"], overnight=updates["end_hour"] < updates["start_hour"]
                    )
                )
            elif updates.get("start_date") is not None and updates.get("end_date") is not None:
                start_date_only = updates["start_date"].date() if hasattr(updates["start_date"], "date") else updates["start_date"]  # datetime -> date
                end_date_only = updates["end_date"].date() if hasattr(updates["end_date"], "date") else updates["end_date"]
                days = compute_daily_duration(start_date_only, end_date_only)
                # مرخصی (نه ماموریت): فقط روزهای کاری (همان قاعده‌ی ثبت)
                target_type = (await self.db.execute(
                    select(LeaveRequestType).where(LeaveRequestType.site_id == site_id, LeaveRequestType.card_no == target_card)
                )).scalars().first()
                if target_type is not None and not target_type.is_mission:
                    kara_names = await self._get_kara_names(site_id, mapping, site_connection)
                    days = await self._daily_leave_days(
                        site_id, current_rows[0].get("EmpNo"), kara_names, site_connection, start_date_only, end_date_only
                    )
                column_updates[mapping.duration_column] = str(days)
        except LeaveRequestRulesError as e:
            raise LeaveRequestError(str(e)) from e

        # تغییر نوع: سه ستون OperationsID / ActionId / Card_No از روی نوع جدید (مثل submit_request)
        if "leave_type_id" in updates and updates["leave_type_id"] is not None:
            leave_type = await self.db.get(LeaveRequestType, updates["leave_type_id"])
            if leave_type is None or leave_type.site_id != site_id:
                raise LeaveRequestError("نوع درخواست موردنظر یافت نشد")
            column_updates[mapping.operations_id_column] = (
                leave_type.operation_id if leave_type.operation_id is not None else (3 if leave_type.is_mission else 5)  # پیش‌فرض: ۳ ماموریت، ۵ مرخصی
            )
            if mapping.action_id_column:
                column_updates[mapping.action_id_column] = leave_type.action_id
            column_updates[mapping.card_no_column] = leave_type.card_no if leave_type.card_no is not None else 0

        # «نظر تأییدکننده» فقط در WF_Reviews.Description نوشته می‌شود، نه در ManagerIdea
        # (مثل کاراوب، تا دو منبع حقیقت واگرا نشوند)؛ ثبت آن در انتهای تابع انجام می‌شود
        new_manager_idea = updates.get("manager_idea")

        if site_connection.db_type == DbType.mssql:
            from app.services import leave_admin
            await leave_admin.apply(self,site_id,site_connection,mapping,original,column_updates,forgotten_cards,
                                    user,reason,new_manager_idea,resolve,expected)
            return
        if column_updates:
            await asyncio.to_thread(_update_request_sync,site_connection,mapping,request_id,column_updates)

        # ثبت نظر تأییدکننده: به‌روزرسانی آخرین Review، و اگر Review ای وجود نداشت
        # (مثلاً مدیر بدون نوشتن نظر تصمیم گرفته بود)، درج ردیف جدید
        if "manager_idea" in updates and mapping.wf_reviews_table_name:
            updated = await asyncio.to_thread(
                _update_review_description_sync,
                site_connection,
                mapping,
                request_id,
                new_manager_idea or "",
            )
            if not updated and mapping.wf_reviews_approved_type_value is not None:
                # تأییدکننده‌ی ثبت‌شده‌ی خودِ درخواست را می‌خوانیم تا ردیف
                # جدید Review به نام همان فرد ثبت شود، نه یک مقدار ساختگی.
                request_id_col = _quote(site_connection.db_type, mapping.request_id_column)
                rows = await asyncio.to_thread(
                    _select_requests_sync,
                    site_connection,
                    mapping,
                    f"{request_id_col} = %(request_id)s",
                    {"request_id": request_id},
                )
                approver_emp_no = rows[0].get("ApprovalByManagerEmpNo") if rows else None
                await asyncio.to_thread(
                    _insert_review_sync,
                    site_connection,
                    mapping,
                    request_id,
                    approver_emp_no or 0,  # اگر تأییدکننده‌ای ثبت نشده، صفر
                    new_manager_idea or "",
                    mapping.wf_reviews_approved_type_value,
                )


def _normalize_row(row: dict, type_lookup: dict | None = None) -> dict:
    """
    ورودی: یک ردیف خام WF_Requests (با نام‌های مستعار _select_requests_sync) و
    نگاشت نوع از _get_type_lookup. دیکشنری پایدار و مستقل از نوع دیتابیس برای
    Schemaهای Pydantic برمی‌گرداند: وضعیت متنی (pending/approved/rejected/cancelled)،
    فیلدهای درخواست و نوع بازشناسی‌شده از ترکیب (OperationsID, ActionId, Card_No).
    اگر type_lookup داده نشود یا تطبیقی نباشد، type_id/type_title خالی می‌مانند (نه خطا).
    """
    # وضعیت: ابطال‌شده در خودِ کاراوب (IsFinalApproved همان ۱ می‌ماند، فقط AcceptCode = ۲۲)،
    # بدون تصمیم = در بررسی، True = تأیید، False = رد
    is_final_approved = row.get("IsFinalApproved")
    if row.get("AcceptCode") == kara_wb.ACCEPT_CANCELLED:
        status = "cancelled"
    elif is_final_approved is None:
        status = "pending"
    elif is_final_approved:
        status = "approved"
    else:
        status = "rejected"

    # بازشناسی نوع درخواست از سه ستون
    operations_id = row.get("OperationsID")
    action_id = row.get("ActionId")
    card_no = row.get("CardNo")
    type_key = (operations_id, action_id, card_no)
    matched_type = (type_lookup or {}).get(type_key)  # (شناسه، عنوان، تردد فراموش‌شده؟، مجوز خروج؟) یا None

    return {
        "request_id": row.get("RequestId"),
        "emp_no": row.get("EmpNo"),
        "submitted_at": row.get("SubmittingDate"),
        "start_date": row.get("StartDate"),
        "end_date": row.get("EndDate"),
        "start_hour": row.get("StartHour"),
        "end_hour": row.get("EndHour"),
        "duration": row.get("Duration"),
        "accept_code": row.get("AcceptCode"),
        "coverage":row.get("_coverage"),
        "status": status,
        "approved_by_emp_no": row.get("ApprovalByManagerEmpNo"),
        "approved_at": row.get("ApprovalDate"),
        "is_mission": operations_id == 3,  # OperationsID=3 یعنی ماموریت
        "description": row.get("Description"),
        "current_approver_emp_no": row.get("CurEmpNo"),
        "manager_idea": row.get("ManagerIdea"),
        "source": row.get("Source"),
        "destination": row.get("Distination"),  # املای ستون در کاراوب همین است
        "type_id": matched_type[0] if matched_type else None,
        "type_title": matched_type[1] if matched_type else None,
        "is_forgotten_punch": bool(matched_type[2]) if matched_type and len(matched_type) > 2 else False,
        # مجوز خروج: نوع علامت‌خورده یا شکل ردیف (StartHour = EndHour با مدت صفر؛ ثبت‌شده در خودِ کاراوب هم)
        "is_exit_permit": bool(matched_type[3]) if matched_type and len(matched_type) > 3 else kara_wb.is_exit_permit(row),
    }
