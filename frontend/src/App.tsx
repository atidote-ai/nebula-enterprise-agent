import { useCallback, useEffect, useState } from 'react';
import { FinancePage } from './components/FinancePage';
import { LoginPage } from './components/LoginPage';
import { PlaceholderPage } from './components/PlaceholderPage';
import { TopNavHeader } from './components/TopNavHeader';
import { WorkbenchPage } from './components/WorkbenchPage';
import {
  clearStoredToken,
  fetchMeApi,
  getStoredToken,
  logoutApi,
  setStoredToken,
  setUnauthorizedHandler,
} from './lib/api';
import type {
  AuthUserInfo,
  LoginResponse,
  NavKey,
  PlaceholderContext,
} from './types/api';

export function App() {
  const [bootstrapping, setBootstrapping] = useState<boolean>(() => Boolean(getStoredToken()));
  const [currentUser, setCurrentUser] = useState<AuthUserInfo | null>(null);
  const [sessionEpoch, setSessionEpoch] = useState<number>(0);
  const [activeNav, setActiveNav] = useState<NavKey>('workbench');
  const [placeholderContext, setPlaceholderContext] = useState<PlaceholderContext | null>(null);
  const [loggingOut, setLoggingOut] = useState<boolean>(false);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  // 彻底清空前端所有登录态、页面导航态与缓存上下文
  const wipeAllFrontendState = useCallback((notice: string | null = null) => {
    clearStoredToken();
    setCurrentUser(null);
    setActiveNav('workbench');
    setPlaceholderContext(null);
    setLoggingOut(false);
    setSessionNotice(notice);
    setSessionEpoch((prev) => prev + 1);
  }, []);

  // 注册全局 401 自动清态拦截
  useEffect(() => {
    setUnauthorizedHandler(() => {
      wipeAllFrontendState('登录凭证已失效或已过期，请重新登录');
    });
    return () => {
      setUnauthorizedHandler(null);
    };
  }, [wipeAllFrontendState]);

  // 首次进入页面时若存在本地令牌，调用 GET /api/v1/auth/me 校验真实身份
  useEffect(() => {
    const token = getStoredToken();
    if (!token) {
      setBootstrapping(false);
      return;
    }

    let cancelled = false;
    (async () => {
      try {
        const me = await fetchMeApi(token);
        if (!cancelled) {
          setCurrentUser(me);
          setActiveNav('workbench');
          setPlaceholderContext(null);
        }
      } catch {
        if (!cancelled) {
          wipeAllFrontendState(null);
        }
      } finally {
        if (!cancelled) {
          setBootstrapping(false);
        }
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [wipeAllFrontendState]);

  const handleLoginSuccess = useCallback((payload: LoginResponse) => {
    // 切换账号瞬间强制递增 sessionEpoch，彻底销毁旧组件树与任何内存残留
    clearStoredToken();
    setStoredToken(payload.access_token);
    setPlaceholderContext(null);
    setActiveNav('workbench');
    setSessionNotice(null);
    setSessionEpoch((prev) => prev + 1);
    setCurrentUser(payload.user);
  }, []);

  const handleLogout = useCallback(async () => {
    const token = getStoredToken();
    setLoggingOut(true);
    // 先立即清除本地令牌并发送后端退出确认，随后彻底重置所有状态
    clearStoredToken();
    await logoutApi(token);
    wipeAllFrontendState(null);
  }, [wipeAllFrontendState]);

  const handleNavigate = useCallback(
    (nextNav: NavKey, context?: PlaceholderContext) => {
      if (!currentUser) return;
      // 非系统管理员严禁进入财务毛利与审计监控页
      if ((nextNav === 'finance' || nextNav === 'audit') && currentUser.role !== 'admin') {
        setActiveNav('workbench');
        setPlaceholderContext(null);
        return;
      }
      setPlaceholderContext(context ?? null);
      setActiveNav(nextNav);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    },
    [currentUser],
  );

  if (bootstrapping) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-[#F2F3F8] text-[13.5px] text-[#64748B]">
        正在校验登录状态…
      </div>
    );
  }

  if (!currentUser) {
    return (
      <LoginPage
        key={`login-${sessionEpoch}`}
        onLoginSuccess={handleLoginSuccess}
        sessionNotice={sessionNotice}
      />
    );
  }

  const safeNav: NavKey =
    (activeNav === 'finance' || activeNav === 'audit') && currentUser.role !== 'admin'
      ? 'workbench'
      : activeNav;

  const sessionInstanceKey = `${sessionEpoch}-${currentUser.username}-${currentUser.role}`;

  return (
    <div key={sessionInstanceKey} className="min-h-screen bg-[#F6F7FA] text-[#111827]">
      <TopNavHeader
        user={currentUser}
        activeNav={safeNav}
        onSelectNav={(nav) => handleNavigate(nav)}
        onLogout={() => void handleLogout()}
        loggingOut={loggingOut}
      />

      <main className="pb-12">
        {safeNav === 'workbench' && (
          <WorkbenchPage
            key={`workbench-${sessionInstanceKey}`}
            user={currentUser}
            onNavigate={handleNavigate}
          />
        )}

        {safeNav === 'finance' && currentUser.role === 'admin' && (
          <FinancePage key={`finance-${sessionInstanceKey}`} />
        )}

        {(safeNav === 'assistant' ||
          safeNav === 'workflow' ||
          safeNav === 'knowledge' ||
          safeNav === 'audit') && (
          <PlaceholderPage
            navKey={safeNav}
            user={currentUser}
            context={placeholderContext}
            onBackToWorkbench={() => handleNavigate('workbench')}
          />
        )}
      </main>
    </div>
  );
}
