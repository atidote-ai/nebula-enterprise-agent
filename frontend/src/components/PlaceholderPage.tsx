import {
  ArrowLeft,
  BookOpen,
  ClipboardCheck,
  type LucideIcon,
  ShieldCheck,
  Sparkles,
} from 'lucide-react';
import type { AuthUserInfo, NavKey, PlaceholderContext } from '../types/api';

interface PlaceholderPageProps {
  navKey: Exclude<NavKey, 'workbench' | 'finance'>;
  user: AuthUserInfo;
  context: PlaceholderContext | null;
  onBackToWorkbench: () => void;
}

const MODULE_META: Record<
  Exclude<NavKey, 'workbench' | 'finance'>,
  {
    title: string;
    subtitle: string;
    icon: LucideIcon;
    roleNote: Record<'admin' | 'buyer' | 'sales', string>;
  }
> = {
  assistant: {
    title: '智能助手',
    subtitle: '融合企业制度检索、受控业务问数与单据起草的一体化对话工作区',
    icon: Sparkles,
    roleNote: {
      admin: '支持跨采购、销售、库存与财务毛利全表只读问数及制度协同查询。',
      buyer: '支持实时库存与供应商采购目录问数、制度查询，以及对话式起草采购补货单。',
      sales: '支持大区客户需求与现货库存问数、制度查询，以及对话式起草销售配货单。',
    },
  },
  workflow: {
    title: '审批中心',
    subtitle: '受控业务工单流转、草稿确认与管理员终审执行台账',
    icon: ClipboardCheck,
    roleNote: {
      admin: '支持审阅采购补货单、销售配货单与请假单，批准后联动更新库存及财务毛利账。',
      buyer: '支持查看本人发起的采购补货单与请假单草稿、确认提交或撤回待审申请。',
      sales: '支持查看本人发起的销售配货单与请假单草稿、确认提交或撤回待审申请。',
    },
  },
  knowledge: {
    title: '企业知识库',
    subtitle: '多格式企业制度、采购规范、售后标准与合规手册统一检索中心',
    icon: BookOpen,
    roleNote: {
      admin: '支持检索全部企业知识文档，并具备新文档上传入库与过期文档清理权限。',
      buyer: '支持检索企业采购审批规范、供应商交付制度与硬件产品技术标准文档。',
      sales: '支持检索销售配货政策、大区履约规范、质保条款与售后服务标准文档。',
    },
  },
  audit: {
    title: '审计监控',
    subtitle: '全链路问答耗时、意图分布与越权访问拦截记录实时监测',
    icon: ShieldCheck,
    roleNote: {
      admin: '仅对系统管理员开放，集中呈现全平台对话审计明细与安全合规统计指标。',
      buyer: '',
      sales: '',
    },
  },
};

export function PlaceholderPage({
  navKey,
  user,
  context,
  onBackToWorkbench,
}: PlaceholderPageProps) {
  const meta = MODULE_META[navKey];
  const Icon = meta.icon;

  return (
    <div className="mx-auto max-w-[1360px] px-6 py-8">
      <div className="rounded-xl border border-[#E6E8EF] bg-white p-10">
        <div className="max-w-[640px]">
          <div className="inline-flex h-10 w-10 items-center justify-center rounded-lg border border-[#E2E8F0] bg-[#F8FAFC] text-[#2563EB]">
            <Icon size={20} strokeWidth={1.6} />
          </div>

          <h1 className="mt-5 text-[20px] font-medium tracking-tight text-[#111827]">
            {meta.title}
          </h1>
          <p className="mt-2 text-[14px] leading-6 text-[#64748B]">{meta.subtitle}</p>

          <div className="mt-6 rounded-lg border border-[#EEF0F5] bg-[#FAFBFD] px-4 py-3.5 text-[13px] leading-6 text-[#475569]">
            <span className="font-medium text-[#1E293B]">当前岗位权限说明（{user.role_label}）：</span>
            <span>{meta.roleNote[user.role]}</span>
          </div>

          {context && (
            <div className="mt-4 rounded-lg border border-[#DBEAFE] bg-[#EFF6FF]/60 px-4 py-3.5 text-[13px] leading-6 text-[#1E3A8A]">
              <div className="font-medium text-[#1E40AF]">{context.title}</div>
              <div className="mt-0.5 text-[#334155]">{context.summary}</div>
              {context.suggestionPrompt && (
                <div className="mt-2 rounded border border-[#BFDBFE] bg-white px-3 py-2 text-[12.5px] text-[#1E293B]">
                  预设业务指令：{context.suggestionPrompt}
                </div>
              )}
            </div>
          )}

          <div className="mt-6 flex items-center gap-3 text-[13px] text-[#64748B]">
            <span>当前为第一阶段界面导航预留入口，核心交互将在第二阶段接入。</span>
          </div>

          <div className="mt-7">
            <button
              type="button"
              onClick={onBackToWorkbench}
              className="inline-flex h-[36px] items-center gap-1.5 rounded-lg border border-[#D5D9E2] bg-white px-4 text-[13px] font-normal text-[#1E293B] transition-colors hover:bg-[#F8FAFC]"
            >
              <ArrowLeft size={14} strokeWidth={1.7} />
              <span>返回工作台</span>
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
