import type {
  AuthUserInfo,
  FinanceSummaryResponse,
  LoginResponse,
  LogoutResponse,
  PortalOverviewResponse,
} from '../types/api';

const TOKEN_STORAGE_KEY = 'nebula_v2_access_token';

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // 忽略受限隐私模式存储异常
  }
}

export function clearStoredToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // 忽略受限隐私模式存储异常
  }
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { skipAuthRedirect?: boolean; tokenOverride?: string | null } = {},
): Promise<T> {
  const { skipAuthRedirect = false, tokenOverride, headers, ...rest } = options;
  const activeToken = tokenOverride !== undefined ? tokenOverride : getStoredToken();

  const reqHeaders: Record<string, string> = {
    Accept: 'application/json',
    ...(headers as Record<string, string> | undefined),
  };

  if (rest.body && !reqHeaders['Content-Type']) {
    reqHeaders['Content-Type'] = 'application/json';
  }

  if (activeToken) {
    reqHeaders.Authorization = `Bearer ${activeToken}`;
  }

  const response = await fetch(path, {
    ...rest,
    headers: reqHeaders,
    cache: 'no-store',
  });

  if (!response.ok) {
    let detailMessage = '';
    try {
      const errPayload = (await response.json()) as { detail?: unknown; message?: unknown };
      if (typeof errPayload?.detail === 'string') {
        detailMessage = errPayload.detail;
      } else if (typeof errPayload?.message === 'string') {
        detailMessage = errPayload.message;
      }
    } catch {
      detailMessage = '';
    }

    if (response.status === 401) {
      if (!skipAuthRedirect) {
        clearStoredToken();
        if (unauthorizedHandler) {
          unauthorizedHandler();
        }
      }
      throw new ApiError(401, detailMessage || '登录状态已失效，请重新登录');
    }

    if (response.status === 403) {
      throw new ApiError(403, detailMessage || '当前身份无权访问该资源');
    }

    throw new ApiError(
      response.status,
      detailMessage || '服务请求暂时未能完成，请稍后重试',
    );
  }

  return (await response.json()) as T;
}

export async function loginApi(username: string, password: string): Promise<LoginResponse> {
  return requestJson<LoginResponse>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
    skipAuthRedirect: true,
    tokenOverride: null,
  });
}

export async function fetchMeApi(token?: string): Promise<AuthUserInfo> {
  return requestJson<AuthUserInfo>('/api/v1/auth/me', {
    method: 'GET',
    ...(token ? { tokenOverride: token } : {}),
  });
}

export async function logoutApi(token: string | null): Promise<LogoutResponse | null> {
  if (!token) {
    return null;
  }
  try {
    return await requestJson<LogoutResponse>('/api/v1/auth/logout', {
      method: 'POST',
      tokenOverride: token,
      skipAuthRedirect: true,
    });
  } catch {
    return null;
  }
}

export async function fetchPortalOverviewApi(): Promise<PortalOverviewResponse> {
  return requestJson<PortalOverviewResponse>('/api/v1/portal/overview', {
    method: 'GET',
  });
}

export async function fetchFinanceSummaryApi(): Promise<FinanceSummaryResponse> {
  return requestJson<FinanceSummaryResponse>('/api/v1/finance/summary', {
    method: 'GET',
  });
}
