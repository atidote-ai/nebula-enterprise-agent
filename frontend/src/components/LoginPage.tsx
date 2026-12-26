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
}

const QUICK_ROLE_PRESETS: QuickRolePreset[] = [
  { label: '系统管理员', username: 'admin', password: '123456' },
  { label: '采购专员', username: 'buyer', password: '123456' },
  { label: '销售专员', username: 'sales', password: '123456' },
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
      setErrorMsg('请输入登录账号');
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
          setErrorMsg('账号或密码不正确，请核对后重试');
        } else {
          setErrorMsg(err.message || '登录服务暂不可用，请稍后重试');
        }
      } else {
        setErrorMsg('网络连接异常，请确认服务已启动');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-[#FAFAFA] px-4 py-12">
      <div className="w-full max-w-[420px] overflow-hidden rounded-[14px] border border-[#E4E4E7] bg-white shadow-[0_1px_2px_rgba(0,0,0,0.03),0_12px_32px_rgba(0,0,0,0.04)]">
        <div className="px-9 pb-8 pt-9">
          <div className="mb-4 flex items-center gap-2 text-[13px] text-[#52525B]">
            <span className="flex h-6 w-6 items-center justify-center rounded-full border border-[#D4D4D8] text-[#18181B]">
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
            <span className="font-medium text-[#18181B]">星云智控</span>
          </div>

          <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            账号登录
          </h1>

          {errorMsg && (
            <div
              role="alert"
              className="mt-4 flex items-start gap-2 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] leading-5 text-[#B91C1C]"
            >
              <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-[#DC2626]" strokeWidth={1.75} />
              <span>{errorMsg}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="mt-6 space-y-4" noValidate>
            <div>
              <label
                htmlFor="login-username"
                className="mb-1.5 block text-[13px] font-medium text-[#52525B]"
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
                placeholder="请输入账号"
                className="h-[40px] w-full rounded-lg border border-[#D4D4D8] bg-white px-3.5 text-[14px] text-[#18181B] placeholder:text-[#A1A1AA] transition-colors focus:border-[#18181B] focus:outline-none focus:ring-2 focus:ring-[#18181B]/10"
              />
            </div>

            <div>
              <label
                htmlFor="login-password"
                className="mb-1.5 block text-[13px] font-medium text-[#52525B]"
              >
                登录密码
              </label>
              <div className="flex h-[40px] items-stretch overflow-hidden rounded-lg border border-[#D4D4D8] bg-white transition-colors focus-within:border-[#18181B] focus-within:ring-2 focus-within:ring-[#18181B]/10">
                <input
                  id="login-password"
                  type={showPassword ? 'text' : 'password'}
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => {
                    setPassword(e.target.value);
                    if (errorMsg) setErrorMsg(null);
                  }}
                  placeholder="请输入密码"
                  className="flex-1 bg-transparent px-3.5 text-[14px] text-[#18181B] placeholder:text-[#A1A1AA] focus:outline-none"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((prev) => !prev)}
                  aria-label={showPassword ? '隐藏密码' : '显示密码'}
                  title={showPassword ? '隐藏密码' : '显示密码'}
                  className="flex w-[42px] items-center justify-center border-l border-[#E4E4E7] text-[#71717A] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
                >
                  {showPassword ? (
                    <EyeOff size={16} strokeWidth={1.7} />
                  ) : (
                    <Eye size={16} strokeWidth={1.7} />
                  )}
                </button>
              </div>
            </div>

            <div className="pt-2">
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex h-[40px] w-full items-center justify-center rounded-lg bg-[#18181B] px-6 text-[14px] font-medium text-white transition-colors hover:bg-[#27272A] active:bg-[#09090B] disabled:cursor-not-allowed disabled:bg-[#D4D4D8]"
              >
                {submitting ? '正在登录…' : '登录'}
              </button>
            </div>
          </form>
        </div>

        <div className="border-t border-[#F4F4F5] bg-[#FAFAFA]/60 px-9 pb-7 pt-5">
          <div className="mb-2.5 text-[12px] text-[#71717A]">快捷填入演示账号</div>
          <div className="flex flex-wrap items-center gap-2">
            {QUICK_ROLE_PRESETS.map((preset) => {
              const isSelected = selectedPresetLabel === preset.label;
              return (
                <button
                  key={preset.label}
                  type="button"
                  onClick={() => handleQuickFill(preset)}
                  className={`inline-flex h-[32px] items-center gap-1.5 rounded-md px-3 text-[12.5px] transition-colors ${
                    isSelected
                      ? 'border border-[#18181B] bg-[#18181B] font-medium text-white'
                      : 'border border-[#E4E4E7] bg-white font-normal text-[#52525B] hover:border-[#D4D4D8] hover:text-[#18181B]'
                  }`}
                >
                  <KeyRound size={12.5} strokeWidth={1.65} />
                  <span>{preset.label}</span>
                </button>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
