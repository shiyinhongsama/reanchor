import { useEffect, useState } from "react";
import { NavLink, Navigate, Route, Routes, useLocation, useNavigate } from "react-router";
import { Activity, FlaskConical, GitCompareArrows, Globe, LogOut, Settings, WalletCards } from "lucide-react";
import { api, auth, type LiveStatus } from "@/lib/api";
import AccountPage from "@/pages/AccountPage";
import BacktestPage from "@/pages/BacktestPage";
import ComparePage from "@/pages/ComparePage";
import ExecutorsPage from "@/pages/ExecutorsPage";
import LoginPage from "@/pages/LoginPage";
import MarketPage from "@/pages/MarketPage";
import SettingsDialog from "@/components/SettingsDialog";
import LogoMark from "@/components/LogoMark";
import { Toaster } from "@/components/ui/sonner";

const NAV_ITEMS = [
  { to: "/market", label: "大盘", desktopLabel: "大盘", icon: Globe },
  { to: "/backtest", label: "回测", desktopLabel: "回测工作台", icon: FlaskConical },
  { to: "/executors", label: "执行器", desktopLabel: "执行器", icon: Activity },
  { to: "/account", label: "账户", desktopLabel: "账户", icon: WalletCards },
  { to: "/compare", label: "对比", desktopLabel: "对比", icon: GitCompareArrows },
];

function useUtcClock() {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000);
    return () => clearInterval(id);
  }, []);
  const p = (x: number) => String(x).padStart(2, "0");
  return `${now.getUTCFullYear()}-${p(now.getUTCMonth() + 1)}-${p(now.getUTCDate())} ${p(now.getUTCHours())}:${p(now.getUTCMinutes())}:${p(now.getUTCSeconds())} UTC`;
}

function Header() {
  const clock = useUtcClock();
  const [alive, setAlive] = useState<boolean | null>(null);
  const [live, setLive] = useState<LiveStatus | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const navigate = useNavigate();

  const logout = () => {
    auth.clear();
    navigate("/login", { replace: true });
  };

  useEffect(() => {
    let stop = false;
    const poll = async () => {
      const ok = await api.health();
      if (stop) return;
      setAlive(ok);
      if (ok) {
        try {
          setLive(await api.liveStatus());
        } catch { /* 状态接口失败不阻塞 */ }
      }
    };
    poll();
    const id = setInterval(poll, 10_000);
    return () => { stop = true; clearInterval(id); };
  }, []);

  const desktopTab = ({ isActive }: { isActive: boolean }) =>
    `whitespace-nowrap px-3 py-2 text-xs tracking-[0.12em] transition-colors border-b-2 cursor-pointer ${
      isActive
        ? "border-primary text-primary"
        : "border-transparent text-muted-foreground hover:text-foreground"
    }`;

  return (
    <>
      <header className="sticky top-0 z-40 flex min-h-12 items-center border-b border-border bg-card px-3 sm:px-4">
        <NavLink to="/market" className="flex h-12 shrink-0 items-center gap-2.5" aria-label="ReAnchor 首页">
          <LogoMark size={28} className="shrink-0 text-primary" />
          <span className="whitespace-nowrap text-sm font-bold tracking-[0.16em]">
            RE<span className="text-primary">·</span>ANCHOR
          </span>
          <span className={`ml-1 ${alive ? "led-live" : "led-off"}`} />
        </NavLink>

        <nav className="ml-6 hidden items-center gap-1 self-stretch md:flex" aria-label="桌面主导航">
          {NAV_ITEMS.map(({ to, desktopLabel, icon: Icon }) => (
            <NavLink key={to} to={to} className={desktopTab}>
              <span className="inline-flex items-center gap-1.5"><Icon size={13} />{desktopLabel}</span>
            </NavLink>
          ))}
        </nav>

        <div className="ml-auto flex h-12 items-center gap-2 text-[11px] text-muted-foreground sm:gap-3">
          {live && (
            <span className="hidden items-center gap-1.5 lg:flex">
              <span className={live.enabled ? "led-warn" : "led-off"} />
              {live.enabled ? "实盘已启用" : "DRY-RUN"}
              <span className="text-foreground">{live.running_executors}</span> 运行中
            </span>
          )}
          <span className="num hidden text-muted-foreground xl:inline">{clock}</span>
          <button
            className="flex h-9 w-9 items-center justify-center text-muted-foreground transition-colors hover:text-primary"
            onClick={() => setSettingsOpen(true)}
            title="设置（API 凭证 / 实盘开关）"
            aria-label="设置"
          >
            <Settings size={16} />
          </button>
          <button
            className="flex h-9 w-9 items-center justify-center text-muted-foreground transition-colors hover:text-down"
            onClick={logout}
            title="退出登录"
            aria-label="退出登录"
          >
            <LogOut size={16} />
          </button>
        </div>
        <SettingsDialog open={settingsOpen} onOpenChange={setSettingsOpen} />
      </header>

      {/* 手机端五个核心入口等宽平铺，避免导航被藏在横向滚动条后。 */}
      <nav
        data-mobile-nav="true"
        aria-label="移动端主导航"
        className="fixed inset-x-0 bottom-0 z-40 grid grid-cols-5 border-t border-border bg-card/95 pb-[env(safe-area-inset-bottom)] backdrop-blur md:hidden"
      >
        {NAV_ITEMS.map(({ to, label, icon: Icon }) => (
          <NavLink
            key={to}
            to={to}
            className={({ isActive }) => `flex h-16 min-w-0 flex-col items-center justify-center gap-1 border-t-2 text-[10px] transition-colors ${
              isActive ? "border-primary bg-primary/5 text-primary" : "border-transparent text-muted-foreground"
            }`}
          >
            <Icon size={17} strokeWidth={1.8} />
            <span className="max-w-full truncate px-0.5">{label}</span>
          </NavLink>
        ))}
      </nav>
    </>
  );
}

export default function App() {
  const { pathname } = useLocation();

  // 登录页独立全屏渲染，不带工作台框架
  if (pathname === "/login") {
    return (
      <>
        <LoginPage />
        <Toaster theme="dark" position="bottom-right" />
      </>
    );
  }
  // 路由守卫：无令牌一律去登录
  if (!auth.token()) {
    return <Navigate to="/login" replace />;
  }

  return (
    <div className="flex min-h-dvh flex-col bg-background lg:h-dvh lg:overflow-hidden">
      <Header />
      <main className="flex min-h-0 min-w-0 flex-1 flex-col pb-[calc(4rem+env(safe-area-inset-bottom))] md:pb-0">
        <Routes>
          <Route path="/" element={<Navigate to="/market" replace />} />
          <Route path="/market" element={<MarketPage />} />
          <Route path="/backtest" element={<BacktestPage />} />
          <Route path="/executors" element={<ExecutorsPage />} />
          <Route path="/account" element={<AccountPage />} />
          <Route path="/compare" element={<ComparePage />} />
          <Route path="*" element={<Navigate to="/backtest" replace />} />
        </Routes>
      </main>
      <Toaster theme="dark" position="bottom-right" />
    </div>
  );
}
