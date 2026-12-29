"""
روتر مرکزی نسخه v1 از API.
همه روترهای endpoint (احراز هویت، پرسنل، سایت‌ها، حضور و غیاب، ارزیابی عملکرد،
مرخصی، بیمه و ...) را با prefix و tag مربوط به خودشان در api_router ثبت می‌کند؛
main.py این روتر را زیر API_V1_PREFIX سوار می‌کند.
"""
from fastapi import APIRouter

from app.api.v1.endpoints import (
    automation,
    automation_letters,
    automation_cartable,
    careers,
    dashboard,
    error_logs,
    retention,
    notification_tracking,
    access_gate,
    announcement,
    attendance,
    auth,
    backup,
    departments,
    employees,
    evaluation_forms,
    evaluation_periods,
    evaluation_process,
    evaluation_reports,
    evaluation_structure,
    bank_accounts,
    family,
    profile_photos,
    feedback,
    hr,
    insurance,
    certificates,
    advances,
    leave_requests,
    leave_requests_admin,
    loans,
    payroll_reconciliation,
    login_security,
    mapping_suggestions,
    mobile,
    portal_mcp,
    mcp_access,
    monthly_attendance,
    notices,
    notification_templates,
    push,
    sites,
    sync,
    system,
    turnover_report,
    users,
    vehicles,
)

api_router = APIRouter()  # روتر تجمیعی که در main.py با prefix نسخه ثبت می‌شود

# ثبت روترهای پایه: احراز هویت، پرسنل، سایت‌ها، واحدها، همگام‌سازی، اطلاعیه‌ها و کاربران
api_router.include_router(auth.router, prefix="/auth", tags=["auth"])
api_router.include_router(employees.router, prefix="/employees", tags=["employees"])
api_router.include_router(sites.router, prefix="/sites", tags=["sites"])
api_router.include_router(departments.router, prefix="/departments", tags=["departments"])
api_router.include_router(sync.router, prefix="/sync", tags=["sync"])
api_router.include_router(dashboard.router, prefix="/dashboard", tags=["dashboard"])
api_router.include_router(notices.router, prefix="/notices", tags=["notices"])
api_router.include_router(
    notification_templates.router, prefix="/notification-templates", tags=["notification-templates"]
)
api_router.include_router(users.router, prefix="/users", tags=["users"])
# اعلان Push، پشتیبان‌گیری و تنظیمات سیستم
api_router.include_router(push.router, prefix="/push", tags=["push"])
api_router.include_router(backup.router, prefix="/backup", tags=["backup"])
api_router.include_router(system.router, prefix="/system", tags=["system"])
api_router.include_router(login_security.router, prefix="/login-security", tags=["login-security"])
api_router.include_router(mcp_access.router, prefix="/mcp/oauth", tags=["mcp"])
api_router.include_router(portal_mcp.router, prefix="/mcp", tags=["mcp"])
api_router.include_router(mobile.router, prefix="/mobile", tags=["mobile"])
# حضور و غیاب، منابع انسانی، خودروها، بیمه، انتقادات و پیشنهاد نگاشت
api_router.include_router(attendance.router, prefix="/attendance", tags=["attendance"])
api_router.include_router(monthly_attendance.router, prefix="/monthly-attendance", tags=["monthly-attendance"])
api_router.include_router(hr.router, prefix="/hr", tags=["hr"])
api_router.include_router(vehicles.router, prefix="/vehicles", tags=["vehicles"])
api_router.include_router(insurance.router, prefix="/insurance", tags=["insurance"])
api_router.include_router(family.router, prefix="/family", tags=["family"])
api_router.include_router(profile_photos.router, prefix="/profile-photo", tags=["profile-photo"])
api_router.include_router(bank_accounts.router, prefix="/bank-accounts", tags=["bank-accounts"])
api_router.include_router(turnover_report.router, prefix="/reports/turnover", tags=["reports"])
api_router.include_router(feedback.router, prefix="/feedback", tags=["feedback"])
api_router.include_router(mapping_suggestions.router, prefix="/mapping-suggestions", tags=["mapping-suggestions"])
# ارزیابی عملکرد: چند روتر زیر prefix مشترک /performance
api_router.include_router(evaluation_structure.router, prefix="/performance", tags=["performance"])
api_router.include_router(evaluation_periods.router, prefix="/performance/periods", tags=["performance"])
api_router.include_router(evaluation_forms.router, prefix="/performance/forms", tags=["performance"])
api_router.include_router(evaluation_process.router, prefix="/performance", tags=["performance"])
api_router.include_router(evaluation_reports.router, prefix="/performance/reports", tags=["performance"])
# مرخصی: روتر کاربر و روتر مدیریتی هر دو زیر /leave-requests
api_router.include_router(leave_requests.router, prefix="/leave-requests", tags=["leave-requests"])
api_router.include_router(leave_requests_admin.router, prefix="/leave-requests", tags=["leave-requests"])
# وام: پرسنل، کارتابل تأیید و مدیریت (مقررات/مالی) زیر /loans
api_router.include_router(loans.router, prefix="/loans", tags=["loans"])
api_router.include_router(payroll_reconciliation.router, prefix="/loans", tags=["loans"])
# مساعده: پرسنل، کارتابل تأیید (گروهی) و مدیریت (تنظیمات/مالی) زیر /advances
api_router.include_router(certificates.router, prefix="/certificates", tags=["certificates"])
api_router.include_router(advances.router, prefix="/advances", tags=["advances"])
# دروازه دسترسی (IP/سایت) و اعلان عمومی
api_router.include_router(access_gate.router, prefix="/access-gate", tags=["access-gate"])
api_router.include_router(announcement.router, prefix="/announcement", tags=["announcement"])
api_router.include_router(notification_tracking.router, prefix="/notification-tracking", tags=["notification-tracking"])
api_router.include_router(retention.router, prefix="/retention", tags=["retention"])
api_router.include_router(error_logs.router, prefix="/error-logs", tags=["error-logs"])
api_router.include_router(automation.router, prefix="/automation", tags=["automation"])
api_router.include_router(automation_letters.router, prefix="/automation", tags=["automation"])
api_router.include_router(automation_cartable.router, prefix="/automation", tags=["automation"])
api_router.include_router(careers.router, prefix="/careers", tags=["careers"])
