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

interface TopNavHeaderProps {
  user: AuthUserInfo;
  activeNav: NavKey;
  onSelectNav: (nav: NavKey) => void;
  onLogout: () => void;
  loggingOut?: boolean;
}

interface NavDefinition {
  key: NavKey;
  label: string;
  icon: LucideIcon;
  adminOnly?: boolean;
}

const ALL_NAV_ITEMS: NavDefinition[] = [
  { key: 'workbench', label: '工作台', icon: LayoutGrid },
  { key: 'finance', label: '财务毛利', icon: TrendingUp, adminOnly: true },
  { key: 'assistant', label: '智能助手', icon: Sparkles },
  { key: 'workflow', label: '审批中心', icon: ClipboardCheck },
  { key: 'knowledge', label: '知识库', icon: BookOpen },
  { key: 'audit', label: '审计监控', icon: ShieldCheck, adminOnly: true },
];

export function TopNavHeader({
  user,
  activeNav,
  onSelectNav,
  onLogout,
  loggingOut = false,
}: TopNavHeaderProps) {
  const isAdmin = user.role === 'admin';
  const visibleNavItems = ALL_NAV_ITEMS.filter((item) => !item.adminOnly || isAdmin);

  return (
    <header className="sticky top-0 z-30 border-b border-[#E6E8EF] bg-white/95 backdrop-blur-sm">
      <div className="mx-auto flex h-[60px] max-w-[1360px] items-center justify-between gap-4 px-6">
        {/* 左侧极简线条品牌标识 */}
        <button
          type="button"
          onClick={() => onSelectNav('workbench')}
          className="flex shrink-0 items-center gap-2.5 text-left focus:outline-none"
        >
          <span className="flex h-7 w-7 items-center justify-center rounded-full border border-[#CBD5E1] text-[#1E293B]">
            <svg
              width="15"
              height="15"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.6"
              strokeLinecap="round"
            >
              <circle cx="12" cy="12" r="8" />
              <path d="M12 4v16M4 12h16M6.5 6.5l11 11M17.5 6.5l-11 11" />
            </svg>
          </span>
          <span className="text-[15px] font-medium tracking-tight text-[#111827]">星云智控</span>
        </button>

        {/* 中部极简下划线导航 */}
        <nav className="flex h-full items-center gap-6 overflow-x-auto" aria-label="主导航">
          {visibleNavItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeNav === item.key;
            return (
              <button
                key={item.key}
                type="button"
                onClick={() => onSelectNav(item.key)}
                className={`relative -mb-px inline-flex h-full shrink-0 items-center gap-1.5 border-b-2 px-1 text-[14px] transition-colors focus:outline-none ${
                  isActive
                    ? 'border-[#111827] font-medium text-[#111827]'
                    : 'border-transparent font-normal text-[#64748B] hover:text-[#111827]'
                }`}
              >
                <Icon
                  size={15}
                  strokeWidth={1.6}
                  className={isActive ? 'text-[#2563EB]' : 'text-[#94A3B8]'}
                />
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>

        {/* 右侧：仅展示纯净中文角色名与极简退出登录按钮 */}
        <div className="flex shrink-0 items-center gap-3.5">
          <div className="flex items-center gap-2 text-[13px] text-[#334155]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#2563EB]" />
            <span>{user.role_label}</span>
          </div>
          <span className="h-3.5 w-px bg-[#E5E7EB]" aria-hidden="true" />
          <button
            type="button"
            onClick={onLogout}
            disabled={loggingOut}
            className="inline-flex items-center gap-1.5 rounded-md px-2.5 py-1.5 text-[13px] font-normal text-[#64748B] transition-colors hover:bg-[#F3F4F6] hover:text-[#111827] disabled:opacity-50"
          >
            <LogOut size={14} strokeWidth={1.65} />
            <span>{loggingOut ? '正在退出…' : '退出登录'}</span>
          </button>
        </div>
      </div>
    </header>
  );
}
