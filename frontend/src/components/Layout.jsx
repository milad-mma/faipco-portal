/**
 * پوسته‌ی اصلی صفحات پس از ورود (Layout).
 * بدون ورودی (props)؛ کاربر، برندینگ و حالت تم را از Context می‌خواند.
 * برای ادمین: AppBar بالا + منوی کناری (Drawer دائمی در دسکتاپ، موقت در موبایل) با آیتم‌های فیلترشده بر اساس مجوز.
 * برای پرسنل غیرادمین: فقط نوار پایین (BottomNavigation) در همه‌ی اندازه‌ها.
 * صفحه‌ی جاری از طریق <Outlet /> رندر می‌شود؛ دیالوگ تغییر رمز، اطلاعیه‌ی پاپ‌آپ و Snackbar پیام‌ها هم اینجا هستند.
 */
import { Suspense, useEffect, useMemo, useState } from "react";
import EvaluationAlerts from "./EvaluationAlerts";
import CreditFooter from "./CreditFooter";
import { Link as RouterLink, Outlet, useLocation, useNavigate } from "react-router-dom";
import {
  AppBar,
  Badge,
  BottomNavigation,
  BottomNavigationAction,
  Box,
  CircularProgress,
  Collapse,
  Drawer,
  IconButton,
  List,
  ListItemButton,
  ListItemIcon,
  ListItemText,
  Menu,
  MenuItem,
  Snackbar,
  Toolbar,
  Tooltip,
  Typography,
} from "@mui/material";
import { useTheme } from "@mui/material/styles";
import DashboardOutlinedIcon from "@mui/icons-material/DashboardOutlined";
import CampaignOutlinedIcon from "@mui/icons-material/CampaignOutlined";
import MenuIcon from "@mui/icons-material/Menu";
import LogoutOutlinedIcon from "@mui/icons-material/LogoutOutlined";
import LockResetOutlinedIcon from "@mui/icons-material/LockResetOutlined";
import NotificationsActiveOutlinedIcon from "@mui/icons-material/NotificationsActiveOutlined";
import AccountCircleOutlinedIcon from "@mui/icons-material/AccountCircleOutlined";
import ExpandMoreIcon from "@mui/icons-material/ExpandMore";
import DarkModeOutlinedIcon from "@mui/icons-material/DarkModeOutlined";
import LightModeOutlinedIcon from "@mui/icons-material/LightModeOutlined";
import { useAuth } from "../context/AuthContext";
import { apiClient } from "../api/client";
import { useBranding } from "../context/BrandingContext";
import { useThemeMode } from "../context/ThemeModeContext";
import { setPresencePage, usePresenceMonitor } from "../utils/presenceSocket";
import AnnouncementDialog from "./AnnouncementDialog";
import MobileAppPrompt from "./MobileAppPrompt";
import MobileAppGate from "./MobileAppGate";
import BrandLogo, { surfaceTitleSx } from "./BrandLogo";
import ChangePasswordDialog from "./ChangePasswordDialog";
import { enablePushNotifications, getPushRegistrationStatus, observePushRegistration, startPushMaintenance, isPushSupported } from "../utils/push";
import { NAV_ITEMS, isItemVisible, itemBadge } from "../config/navItems";

// شمارنده‌ی هشدار کنار عنوان منو (مثلاً ترک کار پرسنل دارای بیمه تکمیلی)؛ صفر = چیزی نمایش داده نمی‌شود
function MenuCount({ value }) {
  if (!value) return null;
  return (
    <Box
      component="span"
      sx={{
        minWidth: 20,
        height: 20,
        px: 0.75,
        borderRadius: 10,
        bgcolor: "error.main",
        color: "#fff",
        fontSize: 12,
        fontWeight: 700,
        display: "inline-flex",
        alignItems: "center",
        justifyContent: "center",
        flexShrink: 0,
        marginInlineStart: 0.5,
      }}
    >
      {value.toLocaleString("fa-IR")}
    </Box>
  );
}

const DRAWER_WIDTH = 260;  // عرض منوی کناری (px)؛ عرض AppBar و main هم بر اساس آن محاسبه می‌شود


export default function Layout() {
  const { user, menuCounts, logout } = useAuth();
  const { sidebarTitle, surfaces } = useBranding();
  const sidebarCfg = surfaces.sidebar;
  const { mode, toggleMode } = useThemeMode();
  const location = useLocation();
  const navigate = useNavigate();
  const [mobileOpen, setMobileOpen] = useState(false);  // باز بودن Drawer موقت در موبایل (ادمین)
  const [menuAnchor, setMenuAnchor] = useState(null);  // عنصر لنگر منوی پروفایل؛ null = منو بسته
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [snackbar, setSnackbar] = useState("");  // متن پیام Snackbar؛ رشته‌ی خالی = پنهان

  // اعلان داخلیِ ثبت استخدام: فقط شمارنده شناسه، بدون داده شخصی و تنها برای HR مجاز.
  useEffect(() => {
    if (!user?.can_manage_careers) return;
    let running = true;
    const key = `careers-last-alert-${user.id}`;
    const check = async () => {
      try {
        const saved = localStorage.getItem(key);
        const { data } = await apiClient.get("/careers/latest", { params: { after: saved ?? undefined } });
        if (!running) return;
        const value = Number(data.latest_id || 0);
        const previous = localStorage.getItem(key);
        if (previous !== null && value > Number(previous)) setSnackbar(data.message || "درخواست استخدام جدیدی دریافت شد.");
        if (previous === null || value > Number(previous)) localStorage.setItem(key, String(value));
      } catch { /* notifications are best effort; backend enforces authorization */ }
    };
    check();
    const timer = setInterval(check, 60000);
    return () => { running = false; clearInterval(timer); };
  }, [user?.id, user?.can_manage_careers]);

  // آیتم‌های منو را بر اساس مجوز کاربر فیلتر می‌کند و مسیر مؤثر هر آیتم والد را تعیین می‌کند.
  const visibleNavItems = useMemo(
    () =>
      NAV_ITEMS.filter((item) => isItemVisible(item, user)).map((item) => {
        // فرزندان مستقل از والد فیلتر می‌شوند؛ کاربر ممکن است فقط بعضی از زیرمنوها را ببیند.
        const filteredChildren = item.children?.filter((child) => isItemVisible(child, user));

        // اگر صفحه‌ی خودِ والد (ownPageCheck در navItems.jsx) برای کاربر در دسترس نیست ولی
        // حداقل یک فرزند در دسترس است، کلیک روی والد به اولین فرزند در‌دسترس می‌رود.
        let effectivePath = item.path;
        if (item.ownPageCheck && !item.ownPageCheck(user) && filteredChildren?.length) {
          effectivePath = filteredChildren[0].path;
        }

        // menuKey ثابت (مسیر تعریف‌شده در navItems) برای کلید React و وضعیت باز/بسته‌ی گروه،
        // مستقل از effectivePath
        return { ...item, menuKey: item.path, path: effectivePath, children: filteredChildren };
      }),
    [user]
  );

  // اگر کاربر حداکثر یک مقصد در دسترس داشته باشد، منوی کناری/همبرگری پنهان
  // و محتوا تمام‌عرض می‌شود (در پوسته‌ی ادمین).
  const hasSingleNavItem = visibleNavItems.length <= 1;

  // کاربر غیرادمین (پرسنل) در همه‌ی اندازه‌های صفحه فقط نوار پایین را می‌بیند (بدون AppBar و Drawer)،
  // صرف‌نظر از تعداد مقصدهایش؛ مقصدهای اضافه از صفحه‌ی «پنل کاربری» (ProfilePage.jsx) در دسترس‌اند.
  // hasSingleNavItem فقط برای پوسته‌ی ادمین (Drawer کامل یا تمام‌عرض) به کار می‌رود.
  const isPersonnelNav = !user?.is_superuser;

  // نشانگر زنده‌ی آنلاین/آفلاین با WebSocket: تا وقتی این کامپوننت mount است یک Session باز می‌ماند
  // و سرور لحظه‌ی قطع اتصال و مدت‌زمان حضور را محاسبه می‌کند.
  // «آنلاین در پرتال» برای همه‌ی پرسنل؛ پایش GPS («آنلاین در محیط کار») فقط داخل اپ اندروید
  usePresenceMonitor(Boolean(user?.employee_id));
  // صفحه‌ی فعلی برای گزارش «پرسنل آنلاین» (فقط مسیر)
  useEffect(() => {
    setPresencePage(location.pathname);
  }, [location.pathname]);

  // وضعیت باز/بسته‌ی زیرمنوها (کلید: مسیر والد)؛ گروهی که خودش یا یکی از فرزندانش فعال است، پیش‌فرض باز است
  const [openMenus, setOpenMenus] = useState(() => {
    const initial = {};
    NAV_ITEMS.forEach((item) => {
      if (item.children?.length) {
        initial[item.path] =
          location.pathname === item.path ||
          item.children.some((child) => location.pathname.startsWith(child.path));
      }
    });
    return initial;
  });

  const [pushStatus, setPushStatus] = useState(getPushRegistrationStatus);
  const pushPermission = pushStatus.permission;
  useEffect(() => {
    const unsubscribe = observePushRegistration(setPushStatus);
    const stop = startPushMaintenance();
    return () => { stop(); unsubscribe(); };
  }, [user?.id]);

  // باز/بسته کردن زیرمنوی یک آیتم والد (فقط نمایش زیرمنو؛ هیچ لینکی باز نمی‌شود)
  function toggleMenu(path) {
    setOpenMenus((prev) => ({ ...prev, [path]: !prev[path] }));
  }

  // با تغییر مسیر، گروهی که صفحه‌ی فعال در آن است باز می‌ماند (گروه‌های دیگر دست نمی‌خورند)
  useEffect(() => {
    const active = NAV_ITEMS.find((item) => item.children?.some((child) => location.pathname.startsWith(child.path)));
    if (active && !openMenus[active.path]) setOpenMenus((prev) => ({ ...prev, [active.path]: true }));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [location.pathname]);

  // عنوان صفحه‌ی جاری برای نوار بالا (از همان آیتم‌های منو)
  const currentTitle = useMemo(() => {
    for (const item of NAV_ITEMS) {
      const child = item.children?.find((c) => location.pathname === c.path);
      if (child) return child.label;
      if (!item.children && location.pathname === item.path) return item.label;
    }
    // مسیرهای تودرتو (مثل /employees/123): نزدیک‌ترین زیرمنو با همان پیشوند
    for (const item of NAV_ITEMS) {
      const child = item.children?.find((c) => c.path !== "/" && location.pathname.startsWith(c.path));
      if (child) return child.label;
    }
    return "";
  }, [location.pathname]);

  const displayName = [user?.first_name, user?.last_name].filter(Boolean).join(" ") || user?.username || "";

  // پالت منوی کناری: پنل سرمه‌ای تیره در هر دو تم (بدون خط جداکننده؛ کنتراست خودش از محتوا جدا می‌کند)
  const theme = useTheme();
  const SB = useMemo(
    () => ({
      bg: theme.palette.mode === "dark" ? "#0B141F" : "#0E2A47",
      headerBg: theme.palette.mode === "dark" ? "#0B141F" : "#0C2440",
      text: "rgba(255,255,255,0.88)",
      muted: "rgba(255,255,255,0.56)",
      hover: "rgba(255,255,255,0.06)",
      active: "rgba(255,255,255,0.13)",
      line: "rgba(255,255,255,0.14)",
      accent: theme.palette.secondary.light,
    }),
    [theme]
  );

  // فعال‌سازی اعلان Push از منوی پروفایل: درخواست اجازه، ثبت اشتراک و نمایش نتیجه در Snackbar
  async function handleEnableNotifications() {
    setMenuAnchor(null);
    try {
      await enablePushNotifications();
      setPushStatus(getPushRegistrationStatus());
      setSnackbar("اشتراک اعلان این دستگاه با موفقیت ثبت شد.");
    } catch (err) {
      setPushStatus(getPushRegistrationStatus());
      setSnackbar(err.message || "فعال‌سازی اعلان با خطا مواجه شد");
    }
  }

  // محتوای منوی کناری (مشترک بین Drawer دائمی و موقت): لوگو/عنوان و فهرست آیتم‌ها.
  // گروه‌ها (آیتم‌های دارای children) فقط باز/بسته می‌شوند و لینکی ندارند؛ زیرمنوها لینک‌اند.
  const drawerContent = (
    <Box sx={{ height: "100%", display: "flex", flexDirection: "column" }}>
      {/* سربرگ منو: لوگو و عنوان سایدبار */}
      <Toolbar sx={{ gap: 1.5, px: 2, minHeight: 72, background: sidebarCfg.background || SB.headerBg }}>
        {/* لوگو روی یک کارت روشن کوچک تا روی پس‌زمینه‌ی تیره خوانا بماند (مگر برندینگ پس‌زمینه‌ی خودش را داده باشد) */}
        <Box
          sx={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            p: 0.75,
            borderRadius: 2,
            bgcolor: sidebarCfg.background ? "transparent" : "#FFFFFF",
            "&:empty": { display: "none" },
          }}
        >
          <BrandLogo surface="sidebar" alt={sidebarTitle} />
        </Box>
        {sidebarCfg.show_title && (
          <Typography noWrap sx={{ color: SB.text, ...surfaceTitleSx(sidebarCfg, "title") }}>
            {sidebarTitle}
          </Typography>
        )}
      </Toolbar>
      {/* فهرست آیتم‌های منو */}
      <List sx={{ px: 1.25, py: 1.5, flexGrow: 1, overflowY: "auto" }}>
        {visibleNavItems.map((item) => {
          const hasChildren = item.children?.length > 0;
          const groupActive = hasChildren && item.children.some((child) => location.pathname.startsWith(child.path));
          const isActive = !hasChildren && location.pathname === item.path;
          const isOpen = hasChildren && (openMenus[item.menuKey] ?? false);

          const rowSx = {
            borderRadius: 2,
            mb: 0.25,
            minHeight: 44,
            px: 1.5,
            color: isActive || groupActive ? "#FFFFFF" : SB.text,
            "&:hover": { backgroundColor: SB.hover },
            "&.Mui-selected": {
              backgroundColor: SB.active,
              "&:hover": { backgroundColor: SB.active },
            },
          };

          return (
            <Box key={item.menuKey}>
              {hasChildren ? (
                // سرگروه: فقط باز/بسته می‌کند (بدون ناوبری)
                <ListItemButton onClick={() => toggleMenu(item.menuKey)} sx={rowSx} aria-expanded={isOpen}>
                  <ListItemIcon sx={{ color: groupActive ? SB.accent : SB.muted, minWidth: 36 }}>{item.icon}</ListItemIcon>
                  <ListItemText
                    primary={item.label}
                    primaryTypographyProps={{ fontWeight: groupActive ? 700 : 600, fontSize: 14.5 }}
                  />
                  <MenuCount value={itemBadge(item, user, menuCounts)} />
                  <ExpandMoreIcon
                    fontSize="small"
                    sx={{
                      color: SB.muted,
                      transition: "transform .2s",
                      transform: isOpen ? "rotate(180deg)" : "none",
                    }}
                  />
                </ListItemButton>
              ) : (
                <ListItemButton
                  component={RouterLink}
                  to={item.path}
                  onClick={() => setMobileOpen(false)}
                  selected={isActive}
                  sx={rowSx}
                >
                  <ListItemIcon sx={{ color: isActive ? SB.accent : SB.muted, minWidth: 36 }}>{item.icon}</ListItemIcon>
                  <ListItemText primary={item.label} primaryTypographyProps={{ fontWeight: isActive ? 700 : 600, fontSize: 14.5 }} />
                  <MenuCount value={itemBadge(item, user, menuCounts)} />
                </ListItemButton>
              )}

              {/* زیرمنوهای جمع‌شونده با خط راهنما */}
              {hasChildren && (
                <Collapse in={isOpen} timeout="auto" unmountOnExit>
                  <List
                    component="div"
                    disablePadding
                    sx={{
                      mb: 0.75,
                      marginInlineStart: theme.spacing(3.25),
                      paddingInlineStart: theme.spacing(1),
                      borderInlineStart: `1px solid ${SB.line}`,
                    }}
                  >
                    {item.children.map((child) => {
                      const isChildActive = location.pathname === child.path;
                      return (
                        <ListItemButton
                          key={child.path}
                          component={RouterLink}
                          to={child.path}
                          onClick={() => setMobileOpen(false)}
                          selected={isChildActive}
                          sx={{
                            borderRadius: 1.5,
                            minHeight: 38,
                            my: 0.25,
                            px: 1.25,
                            color: isChildActive ? "#FFFFFF" : SB.muted,
                            "&:hover": { color: SB.text, backgroundColor: SB.hover },
                            "&.Mui-selected": {
                              backgroundColor: SB.active,
                              color: "#FFFFFF",
                              "&:hover": { backgroundColor: SB.active },
                            },
                          }}
                        >
                          <ListItemIcon sx={{ color: "inherit", minWidth: 30, "& svg": { fontSize: 18 } }}>{child.icon}</ListItemIcon>
                          <ListItemText
                            primary={child.label}
                            primaryTypographyProps={{ fontSize: 13.5, fontWeight: isChildActive ? 700 : 500, noWrap: true }}
                          />
                          <MenuCount value={itemBadge(child, user, menuCounts)} />
                        </ListItemButton>
                      );
                    })}
                  </List>
                </Collapse>
              )}
            </Box>
          );
        })}
      </List>
      {/* فوتر «طراحی و توسعه» پایین سایدبار ادمین (منو اسکرول می‌خورد و این ثابت می‌ماند) */}
      <CreditFooter sx={{ borderRadius: 0, flexShrink: 0, py: 1.25, fontSize: 11.5 }} />
    </Box>
  );

  return (
    <Box
      sx={{
        display: "flex",
        // ادمین: جهت row تا Drawer دائمی کنار محتوا قرار بگیرد؛ پرسنل: ستونی (محتوا + نوار پایین)
        flexDirection: isPersonnelNav ? "column" : "row",
        ...(isPersonnelNav
          ? {
              // پرسنل: پوسته دقیقاً هم‌ارتفاع Viewport با overflow:hidden است و هرگز اسکرول نمی‌شود؛
              // فقط ناحیه‌ی main اسکرول می‌خورد و نوار پایین فرزند عادی آخر ستون Flex است،
              // پس همیشه پایین صفحه دیده می‌شود و روی محتوا نمی‌افتد.
              // از 100dvh استفاده می‌شود تا ارتفاع با فضای واقعی قابل‌مشاهده (با وجود نوار آدرس مرورگر موبایل)
              // هماهنگ باشد؛ 100vh برای مرورگرهایی که dvh را نمی‌شناسند جایگزین است.
              height: "100vh",
              "@supports (height: 100dvh)": {
                height: "100dvh",
              },
              overflow: "hidden",
              // ناحیه‌ی امن ناچ / Dynamic Island روی خودِ پوسته (نه داخل ناحیه‌ی اسکرول): محتوای اسکرول‌شده هرگز زیر
              // ناچ نمی‌رود؛ در حالت افقی گوشه‌های ناچ‌دار هم کنار گذاشته می‌شوند
              pt: "env(safe-area-inset-top, 0px)",
              pl: "env(safe-area-inset-left, 0px)",
              pr: "env(safe-area-inset-right, 0px)",
              boxSizing: "border-box",
              bgcolor: "background.default",
            }
          : {
              // ادمین: حداقل ارتفاع به اندازه‌ی Viewport؛ اسکرول عادی صفحه (گوشه‌های ناچ در حالت افقی کنار گذاشته می‌شوند)
              minHeight: "100vh",
              pl: "env(safe-area-inset-left, 0px)",
              pr: "env(safe-area-inset-right, 0px)",
            }),
      }}
    >
      {/* نوار بالای صفحه (فقط ادمین): دکمه‌ی منوی موبایل و منوی پروفایل */}
      <AppBar
        position="fixed"
        elevation={0}
        color="inherit"
        sx={{
          // پرسنل نوار بالا را نمی‌بینند؛ «پنل کاربری» یک تب در نوار پایین است
          display: isPersonnelNav ? "none" : "flex",
          width: hasSingleNavItem ? "100%" : { md: `calc(100% - ${DRAWER_WIDTH}px)` },
          bgcolor: "background.default",
          zIndex: (t) => t.zIndex.drawer + 1,
          // AppBar ثابت بالای صفحه است؛ فاصله‌ی ناحیه‌ی امن بالا (ناچ / Dynamic Island) در حالت
          // viewport-fit=cover اعمال می‌شود تا دکمه‌ها قابل لمس بمانند.
          pt: "env(safe-area-inset-top, 0px)",
        }}
      >
        <Toolbar sx={{ justifyContent: "space-between" }}>
          {/* دکمه‌ی همبرگری فقط در موبایل و فقط وقتی بیش از یک مقصد وجود دارد */}
          {!hasSingleNavItem && (
            <IconButton
              edge="start"
              sx={{ display: { md: "none" } }}
              onClick={() => setMobileOpen((prev) => !prev)}
            >
              <MenuIcon />
            </IconButton>
          )}

          {/* عنوان صفحه‌ی جاری */}
          <Typography variant="subtitle1" fontWeight={800} noWrap sx={{ flexGrow: 1, minWidth: 0 }}>
            {currentTitle}
          </Typography>

          {/* نام کاربر و منوی پروفایل: اعلان‌ها، تغییر تم، تغییر رمز و خروج */}
          <Box sx={{ display: "flex", alignItems: "center", gap: 0.5, flexShrink: 0 }}>
            <Box sx={{ textAlign: "right", display: { xs: "none", sm: "block" } }}>
              <Typography variant="body2" fontWeight={700} noWrap>
                {displayName}
              </Typography>
              {(user?.position_title || user?.site_name) && (
                <Typography variant="caption" color="text.secondary" noWrap sx={{ display: "block" }}>
                  {[user?.position_title, user?.site_name].filter(Boolean).join(" · ")}
                </Typography>
              )}
            </Box>
            <Tooltip title="حساب کاربری">
              <IconButton onClick={(e) => setMenuAnchor(e.currentTarget)} sx={{ color: "primary.main" }}>
                <AccountCircleOutlinedIcon sx={{ fontSize: 34 }} />
              </IconButton>
            </Tooltip>
            <Menu anchorEl={menuAnchor} open={Boolean(menuAnchor)} onClose={() => setMenuAnchor(null)}>
              {isPushSupported() && (
                <MenuItem onClick={handleEnableNotifications} disabled={pushPermission === "denied" || pushStatus.checking}>
                  <ListItemIcon>
                    <NotificationsActiveOutlinedIcon
                      fontSize="small"
                      color={pushStatus.registered ? "success" : "inherit"}
                    />
                  </ListItemIcon>
                  {pushStatus.registered
                    ? "اشتراک اعلان ثبت شده ✓"
                    : pushPermission === "denied"
                      ? "اعلان‌ها مسدود شده (از تنظیمات مرورگر باز کنید)"
                      : pushStatus.checking ? "در حال بررسی اعلان‌ها" : pushPermission === "granted" ? "تلاش مجدد برای ثبت اعلان" : "فعال‌سازی اعلان‌ها"}
                </MenuItem>
              )}
              <MenuItem
                onClick={() => {
                  toggleMode();
                }}
              >
                <ListItemIcon>
                  {mode === "dark" ? (
                    <LightModeOutlinedIcon fontSize="small" />
                  ) : (
                    <DarkModeOutlinedIcon fontSize="small" />
                  )}
                </ListItemIcon>
                {mode === "dark" ? "استایل کلاسیک (روشن)" : "استایل مدرن (تیره)"}
              </MenuItem>
              <MenuItem
                onClick={() => {
                  setMenuAnchor(null);
                  setPasswordDialogOpen(true);
                }}
              >
                <ListItemIcon>
                  <LockResetOutlinedIcon fontSize="small" />
                </ListItemIcon>
                تغییر رمز عبور
              </MenuItem>
              <MenuItem onClick={logout}>
                <ListItemIcon>
                  <LogoutOutlinedIcon fontSize="small" />
                </ListItemIcon>
                خروج از حساب
              </MenuItem>
            </Menu>
          </Box>
        </Toolbar>
      </AppBar>

      {/*
        در RTL، stylis-plugin-rtl مقادیر فیزیکی left/right را برعکس می‌کند؛ بنابراین anchor="left"
        پس از برعکس‌شدن، Drawer را در سمت راست صفحه قرار می‌دهد. (Drawer دائمی: فقط دسکتاپ ادمین)
      */}
      {!isPersonnelNav && (
        <Drawer
          variant="permanent"
          anchor="left"
          sx={{
            display: { xs: "none", md: "block" },
            width: DRAWER_WIDTH,
            flexShrink: 0,
            "& .MuiDrawer-paper": {
              width: DRAWER_WIDTH,
              boxSizing: "border-box",
              border: "none",
              backgroundColor: SB.bg,
              color: SB.text,
            },
          }}
          open
        >
          {drawerContent}
        </Drawer>
      )}

      {/* Drawer موقت برای موبایل ادمین؛ با دکمه‌ی همبرگری باز می‌شود */}
      {!isPersonnelNav && (
        <Drawer
          variant="temporary"
          anchor="left"
          open={mobileOpen}
          onClose={() => setMobileOpen(false)}
          ModalProps={{ keepMounted: true }}
          sx={{
            display: { xs: "block", md: "none" },
            "& .MuiDrawer-paper": { width: DRAWER_WIDTH, backgroundColor: SB.bg, color: SB.text, border: "none" },
          }}
        >
          {drawerContent}
        </Drawer>
      )}

      {/* ناحیه‌ی اصلی محتوا؛ صفحه‌ی جاری از طریق Outlet اینجا رندر می‌شود */}
      <Box
        component="main"
        sx={{
          minWidth: 0,
          width: isPersonnelNav ? "100%" : { xs: "100%", md: `calc(100% - ${DRAWER_WIDTH}px)` },
          p: { xs: 2, md: 4 },
          ...(isPersonnelNav
            ? {
                // پرسنل: flex:1 تمام فضای باقی‌مانده‌ی ستون را می‌گیرد و خودِ این Box با overflowY:auto اسکرول می‌شود.
                flex: 1,
                overflowY: "auto",
                overflowX: "hidden",
                mt: 0,
                // فاصله‌ی ناچ روی پوسته‌ی بیرونی اعمال شده؛ این‌جا فقط فاصله‌ی عادی بالای محتوا
                pt: 2,
              }
            : {
                // ادمین: فاصله‌ی بالا به اندازه‌ی AppBar ثابت + ناحیه‌ی امن ناچ (که AppBar هم همین‌قدر بلندتر شده)؛
                // قبلاً فقط ۶۴px بود و بالای هر صفحه به اندازه‌ی ناچ زیر AppBar می‌رفت
                flexGrow: 1,
                mt: "calc(64px + env(safe-area-inset-top, 0px))",
                overflowX: "hidden",
              }),
        }}
      >
        {/* یادآور نصب/فعال‌سازی اپ اندروید (فقط روی گوشی اندروید) */}
        <Box sx={{ mx: { xs: -2, md: -4 }, mt: { xs: -2, md: -4 }, mb: 2, "&:empty": { display: "none" } }}>
          <MobileAppPrompt user={user} />
        </Box>
        {/* قفل مرورگر اندروید (فقط از اپ) و قفل دسترسی‌های اپ؛ تمام‌صفحه روی همه‌چیز */}
        <MobileAppGate user={user} />
        {user?.employee_id && <EvaluationAlerts key={user.id + "-" + user.employee_id} />}
        {/* صفحه‌ها تنبل بارگذاری می‌شوند؛ تا آماده شدن chunk صفحه، منو و نوار بالا سر جایشان می‌مانند */}
        <Suspense
          fallback={
            <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
              <CircularProgress />
            </Box>
          }
        >
          <Outlet />
        </Suspense>
      </Box>

      {/* نوار پایین برای همه‌ی کاربران غیرادمین در همه‌ی اندازه‌های صفحه: داشبورد، اطلاعیه‌ها و پنل کاربری.
          تب فعال از روی پیشوند مسیر جاری تعیین می‌شود. */}
      {isPersonnelNav && (
        <BottomNavigation
          value={
            location.pathname.startsWith("/profile")
              ? "/profile"
              : location.pathname.startsWith("/notices")
                ? "/notices"
                : "/my-dashboard"
          }
          onChange={(_, newValue) => navigate(newValue)}
          showLabels
          sx={{
            // position:fixed نیست؛ فرزند آخر ستون Flex پوسته است و چون پوسته هم‌ارتفاع Viewport است
            // همیشه پایین صفحه می‌ماند. ارتفاع و padding پایین، ناحیه‌ی امن پایین را هم در نظر می‌گیرند.
            display: "flex",
            flexShrink: 0,
            borderTop: "1px solid",
            borderColor: "divider",
            height: `calc(68px + env(safe-area-inset-bottom, 0px))`,
            pb: "env(safe-area-inset-bottom, 0px)",
          }}
        >
          <BottomNavigationAction label="داشبورد" value="/my-dashboard" icon={<DashboardOutlinedIcon />} />
          <BottomNavigationAction label="اطلاعیه‌ها" value="/notices" icon={<CampaignOutlinedIcon />} />
          <BottomNavigationAction
            label="پنل کاربری"
            value="/profile"
            icon={
              // شمارنده‌ی قرمز: بانک‌های اجباریِ تکمیل‌نشده در «اطلاعات بانکی»
              <Badge color="error" badgeContent={user?.bank_info_missing_count || 0} invisible={!user?.bank_info_missing_count}>
                <AccountCircleOutlinedIcon />
              </Badge>
            }
          />
        </BottomNavigation>
      )}

      <ChangePasswordDialog open={passwordDialogOpen} onClose={() => setPasswordDialogOpen(false)} />

      {/* اطلاعیه‌ی پاپ‌آپ اینجا mount می‌شود چون Layout فقط برای کاربر واردشده رندر می‌شود
          (در صفحه‌ی ورود درخواستش با 401 رد می‌شد). */}
      <AnnouncementDialog />

      {/* پیام نتیجه‌ی فعال‌سازی اعلان */}
      <Snackbar
        open={Boolean(snackbar)}
        autoHideDuration={4000}
        onClose={() => setSnackbar("")}
        message={snackbar}
        anchorOrigin={{ vertical: "bottom", horizontal: "center" }}
      />
    </Box>
  );
}
