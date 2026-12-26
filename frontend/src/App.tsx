import { useCallback, useEffect, useState } from 'react';
import { AssistantPage } from './components/AssistantPage';
import { AuditPage } from './components/AuditPage';
import { FinancePage } from './components/FinancePage';
import { KnowledgePage } from './components/KnowledgePage';
import { LoginPage } from './components/LoginPage';
import { SidebarNav } from './components/SidebarNav';
import { WorkbenchPage } from './components/WorkbenchPage';
import { type StatusFilterKey, WorkflowPage } from './components/WorkflowPage';
import {
  clearStoredToken,
  fetchMeApi,
  fetchWorkflowTicketsApi,
  getStoredToken,
  logoutApi,
  setStoredToken,
  setUnauthorizedHandler,
} from './lib/api';
import type {
  AssistantPrefill,
  AuthUserInfo,
  LoginResponse,
  NavKey,
} from './types/api';

export function App() {
  const [bootstrapping, setBootstrapping] = useState<boolean>(() => Boolean(getStoredToken()));
  const [currentUser, setCurrentUser] = useState<AuthUserInfo | null>(null);
  const [sessionEpoch, setSessionEpoch] = useState<number>(0);
  const [activeNav, setActiveNav] = useState<NavKey>('workbench');
  const [assistantPrefill, setAssistantPrefill] = useState<AssistantPrefill | null>(null);
  const [workflowInitialStatus, setWorkflowInitialStatus] = useState<StatusFilterKey>('all');
  const [pendingTicketCount, setPendingTicketCount] = useState<number>(0);
  const [dataRefreshKey, setDataRefreshKey] = useState<number>(0);
  const [loggingOut, setLoggingOut] = useState<boolean>(false);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  // 彻底清空前端所有登录态、对话流、导航态与缓存上下文
  const wipeAllFrontendState = useCallback((notice: string | null = null) => {
    clearStoredToken();
    setCurrentUser(null);
    setActiveNav('workbench');
    setAssistantPrefill(null);
    setWorkflowInitialStatus('all');
    setPendingTicketCount(0);
    setDataRefreshKey(0);
    setLoggingOut(false);
    setSessionNotice(notice);
    setSessionEpoch((prev) => prev + 1);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      wipeAllFrontendState('登录凭证已失效，请重新登录');
    });
    return () => {
      setUnauthorizedHandler(null);
    };
  }, [wipeAllFrontendState]);

  const refreshAdminPendingCount = useCallback(async (role: string) => {
    if (role !== 'admin') {
      setPendingTicketCount(0);
      return;
    }
    try {
      const res = await fetchWorkflowTicketsApi({
        status: 'pending_approval',
        limit: 1,
        offset: 0,
      });
      setPendingTicketCount(res.total);
    } catch {
      // 忽略静默角标刷新异常
    }
  }, []);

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
          setAssistantPrefill(null);
          setWorkflowInitialStatus('all');
          void refreshAdminPendingCount(me.role);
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
  }, [wipeAllFrontendState, refreshAdminPendingCount]);

  const handleLoginSuccess = useCallback(
    (payload: LoginResponse) => {
      clearStoredToken();
      setStoredToken(payload.access_token);
      setAssistantPrefill(null);
      setWorkflowInitialStatus('all');
      setPendingTicketCount(0);
      setDataRefreshKey(0);
      setActiveNav('workbench');
      setSessionNotice(null);
      setSessionEpoch((prev) => prev + 1);
      setCurrentUser(payload.user);
      void refreshAdminPendingCount(payload.user.role);
    },
    [refreshAdminPendingCount],
  );

  const handleLogout = useCallback(async () => {
    const token = getStoredToken();
    setLoggingOut(true);
    clearStoredToken();
    await logoutApi(token);
    wipeAllFrontendState(null);
  }, [wipeAllFrontendState]);

  const handleGlobalDataMutated = useCallback(() => {
    setDataRefreshKey((prev) => prev + 1);
    if (currentUser?.role === 'admin') {
      void refreshAdminPendingCount('admin');
    }
  }, [currentUser, refreshAdminPendingCount]);

  const handleNavigate = useCallback(
    (
      nextNav: NavKey,
      options?: { prefill?: AssistantPrefill; workflowStatus?: StatusFilterKey },
    ) => {
      if (!currentUser) return;
      if ((nextNav === 'finance' || nextNav === 'audit') && currentUser.role !== 'admin') {
        setActiveNav('workbench');
        setAssistantPrefill(null);
        return;
      }
      if (options?.prefill) {
        setAssistantPrefill(options.prefill);
      }
      if (nextNav === 'workflow') {
        setWorkflowInitialStatus(options?.workflowStatus ?? 'all');
      }
      setActiveNav(nextNav);
      if (nextNav !== 'assistant' && nextNav !== 'workflow') {
        window.scrollTo({ top: 0, behavior: 'smooth' });
      }
    },
    [currentUser],
  );

  if (bootstrapping) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-white text-[13.5px] text-[#71717A]">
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
  const isFullHeightView = safeNav === 'assistant' || safeNav === 'workflow';

  return (
    <div key={sessionInstanceKey} className="flex min-h-screen bg-white text-[#18181B]">
      <SidebarNav
        user={currentUser}
        activeNav={safeNav}
        pendingTicketCount={pendingTicketCount}
        onSelectNav={(nav) => handleNavigate(nav)}
        onLogout={() => void handleLogout()}
        loggingOut={loggingOut}
      />

      <main
        className={`min-w-0 flex-1 bg-white ${
          isFullHeightView ? 'h-screen overflow-hidden' : 'min-h-screen pb-12'
        }`}
      >
        {safeNav === 'workbench' && (
          <WorkbenchPage
            key={`workbench-${sessionInstanceKey}`}
            user={currentUser}
            refreshSignal={dataRefreshKey}
            onNavigate={handleNavigate}
            onPendingCountSync={setPendingTicketCount}
          />
        )}

        {safeNav === 'finance' && currentUser.role === 'admin' && (
          <FinancePage
            key={`finance-${sessionInstanceKey}`}
            refreshSignal={dataRefreshKey}
          />
        )}

        {safeNav === 'assistant' && (
          <AssistantPage
            key={`assistant-${sessionInstanceKey}`}
            user={currentUser}
            prefill={assistantPrefill}
            onConsumePrefill={() => setAssistantPrefill(null)}
            onGlobalDataMutated={handleGlobalDataMutated}
          />
        )}

        {safeNav === 'workflow' && (
          <WorkflowPage
            key={`workflow-${sessionInstanceKey}`}
            user={currentUser}
            initialStatusFilter={workflowInitialStatus}
            onGlobalDataMutated={handleGlobalDataMutated}
          />
        )}

        {safeNav === 'knowledge' && (
          <KnowledgePage
            key={`knowledge-${sessionInstanceKey}`}
            user={currentUser}
          />
        )}

        {safeNav === 'audit' && currentUser.role === 'admin' && (
          <AuditPage key={`audit-${sessionInstanceKey}`} />
        )}
      </main>
    </div>
  );
}
