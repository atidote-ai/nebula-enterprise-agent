import React, { useState } from 'react';
import { AlertCircle, Eye, EyeOff, KeyRound } from 'lucide-react';
import { ApiError, loginApi } from '../lib/api';
import type { LoginResponse } from '../types/api';

interface LoginPageProps {
  onLoginSuccess: (payload: LoginResponse) => void;
  sessionNotice?: string | null;
}

interface QuickRolePreset {
  label: string;
  username: string;
  password: string;
  hint: string;
}

const QUICK_ROLE_PRESETS: QuickRolePreset[] = [
  {
    label: '系统管理员',
    username: 'admin',
    password: '123456',
    hint: '全局库存、大区需求、财务毛利与终审管理',
  },
  {
    label: '采购专员',
    username: 'buyer',
    password: '123456',
    hint: '实时库存监测、供应商进价与采购补货台账',
  },
  {
    label: '销售专员',
    username: 'sales',
    password: '123456',
    hint: '大区客户需求、现货覆盖对比与销售配货台账',
  },
];

export function LoginPage({ onLoginSuccess, sessionNotice }: LoginPageProps) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(sessionNotice || null);
  const [selectedPresetLabel, setSelectedPresetLabel] = useState<string | null>(null);

  const handleQuickFill = (preset: QuickRolePreset) => {
    setUsername(preset.username);
    setPassword(preset.password);
    setSelectedPresetLabel(preset.label);
    setErrorMsg(null);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const trimmedUser = username.trim();
    if (!trimmedUser) {
      setErrorMsg('请输入企业登录账号');
      return;
    }
    if (!password) {
      setErrorMsg('请输入登录密码');
      return;
    }

    setSubmitting(true);
    setErrorMsg(null);
    try {
      const result = await loginApi(trimmedUser, password);
      onLoginSuccess(result);
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 401) {
          setErrorMsg('账号或密码不正确，请核对后重新输入');
        } else {
          setErrorMsg(err.message || '登录服务暂时不可用，请稍后重试');
        }
      } else {
        setErrorMsg('网络连接异常，请确认服务已启动后重试');
      }
    } finally {
      setSubmitting(false);
    }
  };

  const selectedPreset = QUICK_ROLE_PRESETS.find((item) => item.label === selectedPresetLabel);

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#F2F3F8] px-4 py-12">
      <div className="w-full max-w-[436px] overflow-hidden rounded-[14px] border border-[#E5E7EF] bg-white shadow-[0_1px_3px_rgba(15,23,42,0.03),0_12px_32px_rgba(15,23,42,0.04)]">
        {/* 上半区：品牌标识与账号密码表单 */}
        <div className="px-9 pb-8 pt-9">
          <div className="mb-3 flex items-center gap-2 text-[13px] text-[#64748B]">
            <span className="flex h-6 w-6 items-center justify-center rounded-full border border-[#CBD5E1] text-[#1E293B]">
              <svg
                width="14"
                height="14"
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
            <span>星云智控 · 企业智能经营平台</span>
          </div>

          <h1 className="text-[21px] font-medium tracking-tight text-[#111827]">账号登录</h1>

          {errorMsg && (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2.5 rounded-[8px] border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] leading-5 text-[#B91C1C]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" strokeWidth={1.75} />
              <span>{errorMsg}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-6 space-y-4" noValidate>
            <div>
              <label
                htmlFor="login-username"
                className="mb-1.5 block text-[13px] font-normal text-[#4B5563]"
              >
                登录账号
              </label>
              <input
                id="login-username"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(e) => {
                  setUsername(e.target.value);
                  setSelectedPresetLabel(null);
                  if (errorMsg) setErrorMsg(null);
                }}
                placeholder="请输入企业账号"
                className="h-[42px] w-full rounded-[8px] border border-[#D4D8E2] bg-white px-3.5 text-[14px] font-normal text-[#111827] placeholder:text-[#9CA3AF] transition-colors focus:border-[#4F5D78] focus:outline-none focus:ring-2 focus:ring-[#4F5D78]/10"
              />
            </div>

            <div>
              <label
                htmlFor="login-password"
                className="mb-1.5 block text-[13px] font-normal text-[#4B5563]"
              >
                登录密码
              </label>
              <div className="flex h-[42px] items-stretch overflow-hidden rounded-[8px] border border-[#D4D8E2] bg-white transition-colors focus-within:border-[#4F5D78] focus-within:ring-2 focus-within:ring-[#4F5D78]/10">
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (errorMsg) setErrorMsg(null);
                  }}
                  placeholder="请输入登录密码"
                  className="flex-1 bg-transparent px-3.5 text-[14px] font-normal text-[#111827] placeholder:text-[#9CA3AF] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? '隐藏密码' : '显示密码'}
                  title={showPassword ? '隐藏密码' : '显示密码'}
                  className="flex w-[44px] items-center justify-center border-l border-[#E5E7EB] text-[#64748B] transition-colors hover:bg-[#F8FAFC] hover:text-[#111827]"
                >
                  {showPassword ? (
                    <EyeOff size={17} strokeWidth={1.75} />
                  ) : (
                    <Eye size={17} strokeWidth={1.75} />
                  )}
                </button>
              </div>
            </div>

            <div className="pt-2">
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex h-[40px] items-center justify-center rounded-full bg-[#5266EB] px-7 text-[14px] font-medium text-white shadow-[0_1px_2px_rgba(82,102,235,0.16)] transition-colors hover:bg-[#4355DB] active:bg-[#394AC8] disabled:cursor-not-allowed disabled:bg-[#AEB8F5]"
              >
                {submitting ? '正在登录…' : '登录系统'}
              </button>
            </div>
          </form>
        </div>

        {/* 分割线以下：极克制的三角色一键填充快捷入口 */}
        <div className="border-t border-[#EEF0F5] bg-white px-9 pb-8 pt-6">
          <div className="flex flex-wrap items-center gap-2">
            {QUICK_ROLE_PRESETS.map((preset) => {
              const isSelected = selectedPresetLabel === preset.label;
              return (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => handleQuickFill(preset)}
                  className={`inline-flex h-[36px] items-center gap-1.5 rounded-full px-3.5 text-[13px] transition-colors ${
                    isSelected
                      ? 'border border-[#C7D2FE] bg-[#EEF2FF] font-medium text-[#3748C7]'
                      : 'border border-transparent bg-[#F3F4F7] font-normal text-[#374151] hover:bg-[#E8EBF1] hover:text-[#111827]'
                  }`}
                >
                  <KeyRound
                    size={13.5}
                    strokeWidth={1.65}
                    className={isSelected ? 'text-[#4F63E7]' : 'text-[#64748B]'}
                  />
                  <span>{preset.label}</span>
                </button>
              );
            })}
          </div>

          <p className="mt-3.5 text-[12.5px] leading-5 text-[#64748B]">
            {selectedPreset
              ? `已填入「${selectedPreset.label}」演示凭据：${selectedPreset.hint}。`
              : '点击上方岗位身份可一键填入演示账号与默认密码，随后点击「登录系统」即可进入。'}
          </p>
        </div>
      </div>
    </div>
  );
}
