/**
 * نقطه‌ی ورود برنامه: ثبت Service Worker، بارگذاری فونت‌های محلی وزیرمتن
 * و رندر درخت Providerها (کش RTL، تم، وضعیت اتصال، برندینگ، مسیریاب، احراز هویت) به همراه App.
 */
import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { CacheProvider } from "@emotion/react";
// فونت وزیرمتن به صورت محلی از پکیج @fontsource/vazirmatn؛ فایل‌ها در زمان Build در خروجی قرار می‌گیرند
// و برنامه به هیچ منبع بیرونی درخواست نمی‌دهد.
// وزن ۸۰۰ برای جاهایی که fontWeight={800} دارند (مثل عنوان صفحه‌ی ورود) لازم است تا مرورگر Bold ساختگی نسازد.
import "@fontsource/vazirmatn/400.css";
import "@fontsource/vazirmatn/500.css";
import "@fontsource/vazirmatn/600.css";
import "@fontsource/vazirmatn/700.css";
import "@fontsource/vazirmatn/800.css";
// قلم‌های اضافه‌ی ویرایشگر نامه (اتوماسیون): نسخ برای متن رسمی، لاله‌زار برای تیتر
import "@fontsource/noto-naskh-arabic/400.css";
import "@fontsource/noto-naskh-arabic/700.css";
import "@fontsource/lalezar/400.css";
import { rtlCache } from "./rtlCache";
import { ThemeModeProvider } from "./context/ThemeModeContext";
import { AuthProvider } from "./context/AuthContext";
import { OnlineStatusProvider } from "./context/OnlineStatusContext";
import { BrandingProvider } from "./context/BrandingContext";
import { registerServiceWorker } from "./utils/serviceWorker";
import "./utils/pwaInstall"; // ثبت زودهنگام listener رویداد beforeinstallprompt
import { listenForForcedRefresh } from "./utils/forcedRefresh";
import { useLocation } from "react-router-dom";
import MandatoryPasswordChangeGuard from "./components/MandatoryPasswordChangeGuard";
import OfflineBanner from "./components/OfflineBanner";
import App from "./App";
import { detectAndroidApp } from "./utils/androidApp";
import { installGlobalErrorReporting } from "./utils/errorReporter";
import AppErrorBoundary from "./components/AppErrorBoundary";

// اجرای داخل اپ اندروید (TWA) قبل از هر درخواست تشخیص داده می‌شود
detectAndroidApp();
// خطاهای JavaScript مرورگر به «گزارش خطاها» فرستاده می‌شوند
installGlobalErrorReporting();

function ReleaseRoute() {
  const { pathname } = useLocation();
  React.useEffect(() => {
    window.dispatchEvent(new Event("faipco-route-ready"));
  }, [pathname]);
  return null;
}
listenForForcedRefresh();
registerServiceWorker(); // ثبت Service Worker برای Precache و Push

ReactDOM.createRoot(document.getElementById("root")).render(
  <React.StrictMode>
    <CacheProvider value={rtlCache}>
      <ThemeModeProvider>
        {/* وضعیت اتصال بیرون از BrowserRouter/AuthProvider است چون AuthContext برای تلاش دوباره پس از وصل شدن اینترنت به آن نیاز دارد */}
        <OnlineStatusProvider>
          <BrandingProvider>
            <BrowserRouter>
              <AuthProvider>
                <AppErrorBoundary>
                  <App />
                </AppErrorBoundary>
                {/* الزام تغییر رمز و بنر آفلاین در سطح ریشه (نه داخل Layout) تا در صفحه‌ی ورود هم دیده شوند */}
                <ReleaseRoute />
                <MandatoryPasswordChangeGuard />
                <OfflineBanner />
              </AuthProvider>
            </BrowserRouter>
          </BrandingProvider>
        </OnlineStatusProvider>
      </ThemeModeProvider>
    </CacheProvider>
  </React.StrictMode>
);
