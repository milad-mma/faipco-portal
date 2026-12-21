import NotificationsActiveOutlinedIcon from "@mui/icons-material/NotificationsActiveOutlined";
import AccountBalanceWalletOutlinedIcon from "@mui/icons-material/AccountBalanceWalletOutlined";
import DashboardOutlinedIcon from "@mui/icons-material/DashboardOutlined";
import PaymentsOutlinedIcon from "@mui/icons-material/PaymentsOutlined";
import GroupOutlinedIcon from "@mui/icons-material/GroupOutlined";
import ApartmentOutlinedIcon from "@mui/icons-material/ApartmentOutlined";
import CorporateFareOutlinedIcon from "@mui/icons-material/CorporateFareOutlined";
import SyncOutlinedIcon from "@mui/icons-material/SyncOutlined";
import CampaignOutlinedIcon from "@mui/icons-material/CampaignOutlined";
import AdminPanelSettingsOutlinedIcon from "@mui/icons-material/AdminPanelSettingsOutlined";
import CloudDownloadOutlinedIcon from "@mui/icons-material/CloudDownloadOutlined";
import RateReviewOutlinedIcon from "@mui/icons-material/RateReviewOutlined";
import AccountTreeOutlinedIcon from "@mui/icons-material/AccountTreeOutlined";
import EventOutlinedIcon from "@mui/icons-material/EventOutlined";
import AssignmentOutlinedIcon from "@mui/icons-material/AssignmentOutlined";
import SystemUpdateAltOutlinedIcon from "@mui/icons-material/SystemUpdateAltOutlined";
import VpnLockOutlinedIcon from "@mui/icons-material/VpnLockOutlined";
import PhoneAndroidOutlinedIcon from "@mui/icons-material/PhoneAndroidOutlined";
import GppMaybeOutlinedIcon from "@mui/icons-material/GppMaybeOutlined";
import LockOutlinedIcon from "@mui/icons-material/LockOutlined";
import SettingsOutlinedIcon from "@mui/icons-material/SettingsOutlined";
import GroupAddOutlinedIcon from "@mui/icons-material/GroupAddOutlined";
import FingerprintOutlinedIcon from "@mui/icons-material/FingerprintOutlined";
import CakeOutlinedIcon from "@mui/icons-material/CakeOutlined";
import DirectionsCarFilledOutlinedIcon from "@mui/icons-material/DirectionsCarFilledOutlined";
import FamilyRestroomOutlinedIcon from "@mui/icons-material/FamilyRestroomOutlined";
import AccountBoxOutlinedIcon from "@mui/icons-material/AccountBoxOutlined";
import HealthAndSafetyOutlinedIcon from "@mui/icons-material/HealthAndSafetyOutlined";
import InsightsOutlinedIcon from "@mui/icons-material/InsightsOutlined";
import WifiTetheringOutlinedIcon from "@mui/icons-material/WifiTetheringOutlined";
import PersonOutlineIcon from "@mui/icons-material/PersonOutline";
import EventNoteOutlinedIcon from "@mui/icons-material/EventNoteOutlined";
import SupervisorAccountOutlinedIcon from "@mui/icons-material/SupervisorAccountOutlined";
import DnsOutlinedIcon from "@mui/icons-material/DnsOutlined";
import BugReportOutlinedIcon from "@mui/icons-material/BugReportOutlined";
import AssessmentOutlinedIcon from "@mui/icons-material/AssessmentOutlined";
import ForumOutlinedIcon from "@mui/icons-material/ForumOutlined";
import AccountBalanceOutlinedIcon from "@mui/icons-material/AccountBalanceOutlined";
import SwapHorizOutlinedIcon from "@mui/icons-material/SwapHorizOutlined";
import EmailOutlinedIcon from "@mui/icons-material/EmailOutlined";
import EditNoteOutlinedIcon from "@mui/icons-material/EditNoteOutlined";
import InboxOutlinedIcon from "@mui/icons-material/InboxOutlined";
import ArticleOutlinedIcon from "@mui/icons-material/ArticleOutlined";
import DrawOutlinedIcon from "@mui/icons-material/DrawOutlined";

/**
 * منبع واحد همه‌ی مقصدهای منوی برنامه.
 * Layout.jsx (منوی کناری/نوار پایین Admin) و ProfilePage.jsx («دسترسی‌های ویژه» کاربران غیر Admin)
 * هر دو از همین آرایه می‌خوانند؛ ProfilePage.jsx آیتم‌های دارای children را مسطح (Flatten) می‌کند
 * چون آن‌جا زیرمنو وجود ندارد. هر مقصد جدید فقط یک‌بار همین‌جا اضافه می‌شود.
 *
 * شکل هر آیتم:
 *   label: متن نمایشی
 *   path: مسیر
 *   icon: JSX آیکون
 *   adminOnly (اختیاری): فقط ادمین اصلی (is_superuser) - نه با مجوز، با خودِ is_superuser
 *   hiddenForAdmin (اختیاری): برعکس - برای ادمین اصلی مخفی است
 *   check (اختیاری): (user) => boolean - اگر تعریف نشود، یعنی محدودیت
 *     خاصی ندارد (فقط adminOnly/hiddenForAdmin ملاک است). برای آیتم‌های
 *     دارای children، اگر check تعریف نشود، خودکار به‌صورت «حداقل یکی
 *     از فرزندان قابل‌دسترسی است» محاسبه می‌شود - یعنی برای اضافه‌کردن
 *     یک زیرمنوی جدید به یک آیتم موجود، هرگز نیازی به دست‌کاری جداگانه
 *     این check نیست.
 *   ownPageCheck (اختیاری، فقط برای آیتم‌های دارای children): اگر خودِ
 *     مسیر والد (نه یکی از فرزندانش) به یک مجوز مشخص و محدودتر از
 *     «هر فرزندی» نیاز دارد (مثلاً صفحه /access فقط با can_manage_users
 *     باز می‌شود، نه با هرکدام از پنج مجوز فرزندانش)، اینجا مشخص کنید -
 *     Layout.jsx در این حالت اگر ownPageCheck کاربر را رد کند ولی
 *     حداقل یک فرزند در دسترس باشد، کلیک روی والد را به همان اولین
 *     فرزند در‌دسترس هدایت می‌کند (نه به یک مسیر بسته).
 *   groupOnly (اختیاری، فقط برای آیتم‌های دارای children): عنوان گروه صفحه
 *     مستقل ندارد؛ در Layout.jsx کلیک روی آن همیشه به اولین زیرمنوی
 *     در‌دسترس همین کاربر می‌رود (مسیر path فقط کلید باز/بسته‌بودن گروه است).
 *   badge (اختیاری): (user) => number — شمارنده‌ی هشدار کنار عنوان (صفر = پنهان)؛ عنوان گروه جمع فرزندانش را
 *     نشان می‌دهد تا با گروه بسته هم دیده شود (مثلاً ترک کار پرسنل دارای بیمه تکمیلی)
 *   children (اختیاری): آرایه‌ای از همین شکل (بدون children تودرتوی بیشتر)
 */
export const NAV_ITEMS = [
  // ترتیب گروه‌ها از کارهای روزمره (پرسنل، تردد، اطلاعیه) به سمت کارهای فنی و کم‌تکرار (دسترسی، سامانه)؛
  // داخل هر گروه پرکاربردترین اول و تنظیمات آخر. گروه‌ها (groupOnly) صفحه‌ی مستقل ندارند و
  // کلیک روی عنوان گروه به اولین زیرمنوی در‌دسترس کاربر می‌رود.
  // داشبورد مدیریتی (فقط ادمین اصلی)
  {
    label: "داشبورد",
    path: "/",
    icon: <DashboardOutlinedIcon />,
    adminOnly: true,
  },
  // گروه پرسنل و سازمان: فهرست پرسنل، واحدها، خودروها و بیمه‌ی تکمیلی
  {
    label: "پرسنل و سازمان",
    path: "/employees",
    icon: <GroupOutlinedIcon />,
    groupOnly: true,
    children: [
      { label: "درخواست‌های استخدام", path: "/careers/admin", icon: <GroupOutlinedIcon />, check: (u) => u?.can_manage_careers, badge: (_, counts) => counts.careers },
      {
        label: "پرسنل",
        path: "/employees",
        icon: <PersonOutlineIcon />,
        check: (u) =>
          u?.can_view_employees ||
          u?.can_update_employees ||
          u?.can_create_employees,
      },
      {
        label: "واحدهای سازمانی",
        path: "/departments",
        icon: <CorporateFareOutlinedIcon />,
        check: (u) => u?.can_manage_sites,
      },
      {
        label: "خودروهای پرسنل",
        path: "/vehicle-report",
        icon: <DirectionsCarFilledOutlinedIcon />,
        check: (u) => u?.can_view_vehicles_report,
      },
      {
        label: "بیمه تکمیلی",
        path: "/insurance/admin",
        icon: <HealthAndSafetyOutlinedIcon />,
        check: (u) => u?.can_view_insurance,
        // ترک کار پرسنل دارای ثبت‌نام که هنوز «بررسی شد» نخورده
        badge: (u) => u?.insurance_left_alerts || 0,
      },
      {
        label: "وام پرسنل",
        path: "/loans/admin",
        icon: <AccountBalanceOutlinedIcon />,
        check: (u) => u?.can_admin_loans,
        badge: (_, counts) => counts.loans,
      },
      {
        label: "مدیریت گواهی‌ها", path: "/certificates/admin", icon: <AccountBalanceOutlinedIcon />, check: (u) => u?.can_admin_certificates,
        badge: (_, counts) => counts.certificates,
      },
      {
        label: "مساعده پرسنل",
        path: "/advances/admin",
        icon: <PaymentsOutlinedIcon />,
        check: (u) => u?.can_admin_advances,
        badge: (_, counts) => counts.advances,
      },
      {
        label: "مشخصات خانوادگی پرسنل",
        path: "/family/admin",
        icon: <FamilyRestroomOutlinedIcon />,
        check: (u) => u?.can_view_family,
        badge: (_, counts) => counts.family,
      },
      {
        label: "عکس پرسنل",
        path: "/photo-requests/admin",
        icon: <AccountBoxOutlinedIcon />,
        check: (u) => u?.can_approve_photos,
        badge: (u) => u?.photo_requests_pending || 0,
      },
      {
        label: "اطلاعات بانکی پرسنل",
        path: "/bank-accounts/admin",
        icon: <AccountBalanceWalletOutlinedIcon />,
        check: (u) => u?.can_view_bank_accounts,
      },
      {
        label: "گزارش جذب و ترک کار",
        path: "/reports/turnover",
        icon: <InsightsOutlinedIcon />,
        check: (u) =>
          u?.can_view_turnover_report || u?.can_manage_turnover_categories,
      },
    ],
  },
  // گروه حضور و غیاب: گزارش تردد، پرسنل آنلاین، اپ اندروید و مرخصی/ماموریت
  {
    label: "حضور و غیاب",
    path: "/clock-in-out-report",
    icon: <FingerprintOutlinedIcon />,
    groupOnly: true,
    children: [
      {
        label: "گزارش ورود و خروج",
        path: "/clock-in-out-report",
        icon: <FingerprintOutlinedIcon />,
        check: (u) => u?.can_manage_clock_records,
      },
      {
        label: "پرسنل آنلاین",
        path: "/presence-report",
        icon: <WifiTetheringOutlinedIcon />,
        check: (u) => u?.can_manage_clock_records,
      },
      {
        label: "گوشی‌ها و اپ اندروید",
        path: "/mobile-devices",
        icon: <PhoneAndroidOutlinedIcon />,
        check: (u) => u?.can_manage_mobile_devices || u?.can_manage_mobile_app,
      },
      {
        label: "درخواست‌های مرخصی",
        path: "/leave-requests/all",
        icon: <EventNoteOutlinedIcon />,
        check: (u) =>
          u?.can_view_leave_requests || u?.can_manage_leave_requests,
      },
      {
        label: "تنظیمات مرخصی/ماموریت",
        path: "/leave-requests/settings",
        icon: <SettingsOutlinedIcon />,
        check: (u) => u?.can_manage_sites || u?.can_manage_leave_settings,
      },
    ],
  },
  // گروه ارتباطات: اطلاعیه‌ها و گزارش آن‌ها، انتقادات و پیشنهادات، پیام‌های تبریک تولد
  {
    label: "ارتباطات",
    path: "/notices",
    icon: <CampaignOutlinedIcon />,
    groupOnly: true,
    children: [
      { label: "اطلاعیه‌ها", path: "/notices", icon: <CampaignOutlinedIcon /> },
      {
        label: "گزارش اطلاعیه‌ها",
        path: "/notice-reports",
        icon: <AssessmentOutlinedIcon />,
        check: (u) => u?.can_view_site_notice_report,
      },
      {
        label: "انتقادات و پیشنهادات",
        path: "/feedback-report",
        icon: <ForumOutlinedIcon />,
        check: (u) => u?.can_view_feedback,
        badge: (_, counts) => counts.feedback,
      },
      {
        label: "پیام‌های تبریک تولد",
        path: "/birthday-messages",
        icon: <CakeOutlinedIcon />,
        check: (u) => u?.can_manage_birthday_messages,
      },
    ],
  },
  // گروه ارزیابی عملکرد: ساختار، فرم‌ها، دوره‌ها و گزارش‌های مدیریتی
  {
    label: "ارزیابی عملکرد",
    path: "/performance/structure",
    icon: <RateReviewOutlinedIcon />,
    groupOnly: true,
    children: [
      {
        label: "ساختار ارزیابی",
        path: "/performance/structure",
        icon: <AccountTreeOutlinedIcon />,
        check: (u) => u?.can_manage_performance_structure,
      },
      {
        label: "فرم‌های ارزیابی",
        path: "/performance/forms",
        icon: <AssignmentOutlinedIcon />,
        check: (u) => u?.can_manage_performance_forms,
      },
      {
        label: "تخصیص فرم‌های ارزیابی",
        path: "/performance/form-rules",
        icon: <AccountTreeOutlinedIcon />,
        check: (u) => u?.can_manage_performance_assignments,
      },
      {
        label: "دوره‌های ارزیابی",
        path: "/performance/periods",
        icon: <EventOutlinedIcon />,
        check: (u) => u?.can_manage_performance_periods,
      },
      {
        label: "گزارش‌های مدیریتی",
        path: "/performance/reports",
        icon: <AssessmentOutlinedIcon />,
        check: (u) => u?.can_view_performance_reports,
      },
    ],
  },
  // گروه کاربران و دسترسی: کاربران، نقش/مجوز، انتصاب گروهی و رنج‌های IP مجاز
  {
    label: "کاربران و دسترسی",
    path: "/access",
    icon: <AdminPanelSettingsOutlinedIcon />,
    groupOnly: true,
    children: [
      {
        label: "کاربران و دسترسی‌ها",
        path: "/access",
        icon: <SupervisorAccountOutlinedIcon />,
        check: (u) => u?.can_manage_users,
      },
      {
        label: "مدیریت نقش/مجوز",
        path: "/role-management",
        icon: <LockOutlinedIcon />,
        check: (u) => u?.can_manage_roles,
      },
      {
        label: "انتصاب دسته‌جمعی نقش",
        path: "/bulk-role-assignment",
        icon: <GroupAddOutlinedIcon />,
        check: (u) => u?.can_manage_users,
      },
      {
        label: "رنج‌های IP مجاز",
        path: "/ip-allowlist",
        icon: <VpnLockOutlinedIcon />,
        check: (u) => u?.can_manage_ip_allowlist,
      },
      {
        label: "امنیت ورود",
        path: "/login-security",
        icon: <GppMaybeOutlinedIcon />,
        check: (u) => u?.can_manage_login_security,
      },
    ],
  },
  // گروه اتوماسیون اداری (docs/office-automation.md) — کارتابل، پیش‌نویس، قالب و تنظیمات
  {
    label: "اتوماسیون اداری",
    path: "/automation/settings",
    icon: <EmailOutlinedIcon />,
    groupOnly: true,
    children: [
      {
        label: "کارتابل من",
        path: "/automation/cartable",
        icon: <InboxOutlinedIcon />,
        check: (u) => u?.can_oa_access,
        badge: (u) => u?.oa_pending || 0, // مسئولیت‌های باز شخصی (خوانده‌نشده‌ها در زبانه‌ی «دریافتی»)
      },
      {
        label: "پیش‌نویس‌های من",
        path: "/automation/drafts",
        icon: <EditNoteOutlinedIcon />,
        check: (u) => u?.can_oa_access,
      },
      {
        label: "امضای من",
        path: "/automation/signature",
        icon: <DrawOutlinedIcon />,
        check: (u) => u?.can_oa_access && u?.employee_id,
      },
      {
        label: "قالب‌های نامه",
        path: "/automation/templates",
        icon: <ArticleOutlinedIcon />,
        check: (u) => u?.can_oa_templates,
      },
      {
        label: "انتقال کارهای باز",
        path: "/automation/transfer",
        icon: <SwapHorizOutlinedIcon />,
        check: (u) => u?.can_oa_reassign,
      },
      {
        label: "تنظیمات اتوماسیون",
        path: "/automation/settings",
        icon: <SettingsOutlinedIcon />,
        check: (u) => u?.can_manage_automation_settings,
      },
    ],
  },
  // گروه سامانه: سایت‌ها، همگام‌سازی، تنظیمات، پشتیبان‌گیری، گزارش خطاها و به‌روزرسانی
  {
    label: "سامانه",
    path: "/sites",
    icon: <DnsOutlinedIcon />,
    groupOnly: true,
    children: [
      {
        label: "سایت‌ها",
        path: "/sites",
        icon: <ApartmentOutlinedIcon />,
        check: (u) => u?.can_view_sites,
      },
      {
        label: "همگام‌سازی دیتابیس",
        path: "/sync",
        icon: <SyncOutlinedIcon />,
        check: (u) => u?.can_manage_sync || u?.can_view_sync || u?.can_run_sync,
      },
      {
        label: "تنظیمات سامانه",
        path: "/system-settings",
        icon: <SettingsOutlinedIcon />,
        check: (u) => u?.can_manage_system_settings,
      },
      {
        label: "پشتیبان‌گیری",
        path: "/backup",
        icon: <CloudDownloadOutlinedIcon />,
        check: (u) => u?.can_manage_backup,
      },
      {
        label: "گزارش خطاها",
        path: "/error-logs",
        icon: <BugReportOutlinedIcon />,
        check: (u) => u?.can_view_error_logs,
      },
      {
        label: "ردیابی اعلان ها",
        path: "/notification-tracking",
        icon: <NotificationsActiveOutlinedIcon />,
        check: (u) => u?.can_view_error_logs,
      },
      {
        label: "بررسی و اعمال آپدیت",
        path: "/update",
        icon: <SystemUpdateAltOutlinedIcon />,
        check: (u) => u?.is_superuser || u?.can_bust_cache, // کارت پاک‌کردن کش برای دارنده‌ی system.cache_bust
      },
    ],
  },
];

/**
 * بررسی نمایش یک آیتم منو برای کاربر. ورودی: آیتم و کاربر جاری؛ خروجی: boolean.
 * ابتدا adminOnly/hiddenForAdmin، سپس check آیتم؛ اگر check نداشت ولی فرزند داشت،
 * نمایش داده می‌شود اگر حداقل یکی از فرزندان قابل مشاهده باشد.
 */
export function isItemVisible(item, user) {
  if (item.adminOnly && !user?.is_superuser) return false;
  if (item.hiddenForAdmin && user?.is_superuser) return false;
  if (item.check) return Boolean(item.check(user));
  if (item.children?.length)
    return item.children.some((child) => isItemVisible(child, user));
  return true;
}

/** شمارنده‌ی هشدار یک آیتم منو؛ گروه = جمع فرزندان قابل‌مشاهده. */
export function itemBadge(item, user, counts = {}) {
  if (!isItemVisible(item, user)) return 0;
  if (item.children?.length) {
    return item.children.reduce((sum, child) => sum + itemBadge(child, user, counts), 0);
  }
  return item.badge ? Number(item.badge(user, counts)) || 0 : 0;
}
