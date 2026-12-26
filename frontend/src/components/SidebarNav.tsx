import {
  BookOpen,
  ClipboardCheck,
  LayoutGrid,
  LogOut,
  type LucideIcon,
  ShieldCheck,
  Sparkles,
  TrendingUp,
} from 'lucide-react';
import type { AuthUserInfo, NavKey } from '../types/api';

interface SidebarNavProps {
  user: AuthUserInfo;
  activeNav: NavKey;
  pendingTicketCount?: number;
  onSelectNav: (nav: NavKey) => void;
  onLogout: () => void;
  loggingOut?: boolean;
}

interface NavItemDef {
  key: NavKey;
  label: string;
  icon: LucideIcon;
}

const CORE_NAV_ITEMS: NavItemDef[] = [
  { key: 'workbench', label: '工作台', icon: LayoutGrid },
  { key: 'assistant', label: '智能助手', icon: Sparkles },
  { key: 'workflow', label: '审批中心', icon: ClipboardCheck },
  { key: 'knowledge', label: '知识库', icon: BookOpen },
];

const ADMIN_NAV_ITEMS: NavItemDef[] = [
  { key: 'finance', label: '财务毛利', icon: TrendingUp },
  { key: 'audit', label: '审计监控', icon: ShieldCheck },
];

export function SidebarNav({
  user,
  activeNav,
  pendingTicketCount = 0,
  onSelectNav,
  onLogout,
  loggingOut = false,
}: SidebarNavProps) {
  const isAdmin = user.role === 'admin';

  const renderNavItem = (item: NavItemDef) => {
    const Icon = item.icon;
    const isActive = activeNav === item.key;
    const showBadge = isAdmin && item.key === 'workflow' && pendingTicketCount > 0;
    return (
      <button
        key={item.key}
        type="button"
        onClick={() => onSelectNav(item.key)}
        className={`flex h-[34px] w-full items-center justify-between rounded-[7px] px-2.5 text-[13.5px] transition-colors focus:outline-none ${
          isActive
            ? 'bg-[#ECECE9] font-medium text-[#18181B]'
            : 'font-normal text-[#52525B] hover:bg-[#F1F1EE] hover:text-[#18181B]'
        }`}
      >
        <span className="flex items-center gap-2.5">
          <Icon
            size={15.5}
            strokeWidth={isActive ? 1.8 : 1.6}
            className={isActive ? 'text-[#18181B]' : 'text-[#71717A]'}
          />
          <span>{item.label}</span>
        </span>
        {showBadge && (
          <span className="rounded bg-[#E5E5E2] px-1.5 py-0.5 text-[11px] font-medium leading-none text-[#52525B] tabular-nums">
            {pendingTicketCount}
          </span>
        )}
      </button>
    );
  };

  return (
    <aside className="sticky top-0 flex h-screen w-[220px] shrink-0 flex-col justify-between border-r border-[#ECECEB] bg-[#F8F8F7] select-none">
      {/* 顶部品牌 + 纵向导航菜单 */}
      <div>
        <div className="flex h-[56px] items-center px-4">
          <button
            type="button"
            onClick={() => onSelectNav('workbench')}
            className="flex items-center gap-2.5 text-left focus:outline-none"
          >
            <span className="flex h-6 w-6 items-center justify-center rounded-full border border-[#D4D4D8] bg-white text-[#18181B]">
              <svg
                width="13"
                height="13"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.7"
                strokeLinecap="round"
              >
                <circle cx="12" cy="12" r="8" />
                <path d="M12 4v16M4 12h16M6.5 6.5l11 11M17.5 6.5l-11 11" />
              </svg>
            </span>
            <span className="text-[14.5px] font-semibold tracking-[-0.01em] text-[#18181B]">
              星云智控
            </span>
          </button>
        </div>

        <nav className="mt-1 px-2.5 space-y-0.5" aria-label="工作区导航">
          {CORE_NAV_ITEMS.map(renderNavItem)}

          {isAdmin && (
            <>
              <div className="px-2.5 pb-1 pt-5 text-[11.5px] font-medium text-[#A1A1AA]">
                经营与合规
              </div>
              {ADMIN_NAV_ITEMS.map(renderNavItem)}
            </>
          )}
        </nav>
      </div>

      {/* 底部纯净中文角色与退出登录 */}
      <div className="border-t border-[#ECECEB] px-3 py-3">
        <div className="flex items-center justify-between gap-2 px-1.5">
          <div className="flex min-w-0 items-center gap-2">
            <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#18181B]" />
            <span className="truncate text-[13px] font-medium text-[#18181B]">
              {user.role_label}
            </span>
          </div>
          <button
            type="button"
            onClick={onLogout}
            disabled={loggingOut}
            title="退出登录"
            className="inline-flex shrink-0 items-center gap-1 rounded-md px-2 py-1 text-[12px] font-normal text-[#71717A] transition-colors hover:bg-[#ECECE9] hover:text-[#18181B] disabled:opacity-50"
          >
            <LogOut size={13} strokeWidth={1.65} />
            <span>{loggingOut ? '退出中' : '退出'}</span>
          </button>
        </div>
      </div>
    </aside>
  );
}
