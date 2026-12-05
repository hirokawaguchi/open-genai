import { clearToken, getIdToken, getToken, login, refreshSession } from '@/local/localAuth';

// 401（認証切れ/不正トークン）を受けたら、壊れたトークンを破棄して
// 素直にログイン画面へ戻す。多重リダイレクトを避けるためのガード付き。
let redirectingToLogin = false;
const handleUnauthorized = (): void => {
  const path = window.location.pathname;
  if (path === '/auth-error' || path === '/signed-out') {
    return;
  }
  // トークンを持っていた（＝認証済みのつもりだった）場合のみ再ログインへ誘導
  if (redirectingToLogin || !getToken()) {
    return;
  }
  redirectingToLogin = true;
  clearToken();
  login();
};

export class ApiError extends Error {
  readonly status: number;
  readonly data: unknown;

  constructor(status: number, data: unknown) {
    super(`Request failed with status ${status}`);
    this.name = 'ApiError';
    this.status = status;
    this.data = data;
  }
}

export const isApiError = (error: unknown): error is ApiError => error instanceof ApiError;

interface ApiResponse<T> {
  data: T;
  status: number;
}

interface RequestOptions {
  params?: Record<string, string | number | boolean | undefined>;
  headers?: Record<string, string>;
}

const buildUrl = (base: string, path: string, params?: RequestOptions['params']): string => {
  const normalizedBase = base.endsWith('/') ? base.slice(0, -1) : base;
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  const combined = `${normalizedBase}${normalizedPath}`;
  // 相対パス（例: /api）は reverse proxy 同一オリジン向け。絶対 URL のみ new URL(単一引数) 可。
  const url = /^https?:\/\//.test(normalizedBase)
    ? new URL(combined)
    : new URL(combined, window.location.origin);

  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined) {
        url.searchParams.set(key, String(value));
      }
    }
  }

  return url.toString();
};

const parseResponseBody = async <T>(res: Response): Promise<T> => {
  const text = await res.text();
  if (!text) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    return text as T;
  }
};

const getAuthHeaders = async (hasBody: boolean): Promise<Record<string, string>> => {
  const token = await getIdToken();
  const headers: Record<string, string> = {};
  if (hasBody) {
    headers['Content-Type'] = 'application/json';
  }
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }
  return headers;
};

const createApiClient = (baseURL: string) => {
  const request = async <T>(
    method: string,
    path: string,
    body?: unknown,
    options?: RequestOptions,
    retried = false,
  ): Promise<ApiResponse<T>> => {
    const url = buildUrl(baseURL, path, options?.params);
    const authHeaders = await getAuthHeaders(body !== undefined);

    const res = await fetch(url, {
      method,
      headers: { ...authHeaders, ...options?.headers },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    if (!res.ok) {
      if (res.status === 401) {
        // すぐログアウトせず、まず JWT のサイレント再発行を 1 回だけ試す。
        // 成功したら同じリクエストを新トークンで再実行する。
        if (!retried && (await refreshSession())) {
          return request<T>(method, path, body, options, true);
        }
        handleUnauthorized();
      }
      const errorData = await parseResponseBody<unknown>(res);
      throw new ApiError(res.status, errorData);
    }

    const data = await parseResponseBody<T>(res);
    return { data, status: res.status };
  };

  const requestBlob = async (
    method: 'GET' | 'POST',
    path: string,
    body: unknown,
    options?: RequestOptions,
    retried = false,
  ): Promise<{ blob: Blob; disposition: string | null; status: number }> => {
    const url = buildUrl(baseURL, path, options?.params);
    const authHeaders = await getAuthHeaders(body !== undefined);

    const res = await fetch(url, {
      method,
      headers: { ...authHeaders, ...options?.headers },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });

    if (!res.ok) {
      if (res.status === 401) {
        if (!retried && (await refreshSession())) {
          return requestBlob(method, path, body, options, true);
        }
        handleUnauthorized();
      }
      const errorData = await parseResponseBody<unknown>(res);
      throw new ApiError(res.status, errorData);
    }

    return {
      blob: await res.blob(),
      disposition: res.headers.get('Content-Disposition'),
      status: res.status,
    };
  };

  const getBinary = async (
    path: string,
    options?: RequestOptions,
    retried = false,
  ): Promise<{ data: ArrayBuffer; status: number }> => {
    const url = buildUrl(baseURL, path, options?.params);
    const authHeaders = await getAuthHeaders(false);
    const res = await fetch(url, {
      method: 'GET',
      headers: { ...authHeaders, ...options?.headers },
    });
    if (!res.ok) {
      if (res.status === 401) {
        if (!retried && (await refreshSession())) {
          return getBinary(path, options, true);
        }
        handleUnauthorized();
      }
      const errorData = await parseResponseBody<unknown>(res);
      throw new ApiError(res.status, errorData);
    }
    if (res.status === 204) {
      return { data: new ArrayBuffer(0), status: 204 };
    }
    return { data: await res.arrayBuffer(), status: res.status };
  };

  const postBinary = async (
    path: string,
    body: Uint8Array,
    retried = false,
  ): Promise<{ status: number }> => {
    const url = buildUrl(baseURL, path);
    const token = await getIdToken();
    const bytes = new ArrayBuffer(body.byteLength);
    new Uint8Array(bytes).set(body);
    const res = await fetch(url, {
      method: 'POST',
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        'Content-Type': 'application/octet-stream',
      },
      body: new Blob([bytes]),
    });
    if (!res.ok) {
      if (res.status === 401) {
        if (!retried && (await refreshSession())) {
          return postBinary(path, body, true);
        }
        handleUnauthorized();
      }
      const errorData = await parseResponseBody<unknown>(res);
      throw new ApiError(res.status, errorData);
    }
    return { status: res.status };
  };

  const putBinary = async <T>(
    path: string,
    body: Blob,
    headers: Record<string, string>,
    retried = false,
  ): Promise<ApiResponse<T>> => {
    const url = buildUrl(baseURL, path);
    const token = await getIdToken();
    const res = await fetch(url, {
      method: 'PUT',
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...headers,
      },
      body,
    });
    if (!res.ok) {
      if (res.status === 401) {
        if (!retried && (await refreshSession())) {
          return putBinary<T>(path, body, headers, true);
        }
        handleUnauthorized();
      }
      const errorData = await parseResponseBody<unknown>(res);
      throw new ApiError(res.status, errorData);
    }
    const data = await parseResponseBody<T>(res);
    return { data, status: res.status };
  };

  return {
    get: <T>(path: string, options?: RequestOptions) => request<T>('GET', path, undefined, options),
    getBlob: (path: string, options?: RequestOptions) =>
      requestBlob('GET', path, undefined, options),
    postBlob: (path: string, body: unknown, options?: RequestOptions) =>
      requestBlob('POST', path, body, options),
    getBinary,
    postBinary,
    putBinary,
    post: <T>(path: string, body?: unknown, options?: RequestOptions) =>
      request<T>('POST', path, body, options),
    put: <T>(path: string, body?: unknown, options?: RequestOptions) =>
      request<T>('PUT', path, body, options),
    patch: <T>(path: string, body?: unknown, options?: RequestOptions) =>
      request<T>('PATCH', path, body, options),
    delete: <T>(path: string, body?: unknown, options?: RequestOptions) =>
      request<T>('DELETE', path, body, options),
  };
};

export const teamApi = createApiClient(import.meta.env.VITE_APP_TEAM_ACCESS_CONTROL_API_ENDPOINT);

export const genUApi = createApiClient(import.meta.env.VITE_APP_API_ENDPOINT);

export const teamApiFetcher = <T>(url: string): Promise<T> =>
  teamApi.get<T>(url).then((res) => res.data);

export const genUApiFetcher = <T>(url: string): Promise<T> =>
  genUApi.get<T>(url).then((res) => res.data);

export type PiiHit = {
  category: string;
  match: string;
  context: string;
  offset?: number;
};

export type UploadPutResponse = {
  warned?: boolean;
  categories?: string[];
  hits?: PiiHit[];
  message?: string;
  // 氏名判定(GiNZA)は保存後に背後で走る。pending の間は pii_poll_url を叩いて取り込む。
  pii_pending?: boolean;
  pii_poll_url?: string;
};

/** 氏名判定の結果取得（/files-pii/{key}）。未完了なら ready:false。 */
export type UploadPiiStatusResponse = {
  ready?: boolean;
  warned?: boolean;
  categories?: string[];
  hits?: PiiHit[];
  message?: string;
};

export const uploadToSignedUrl = async (
  url: string,
  data: File | Blob,
  contentType: string,
): Promise<Response> => {
  const res = await fetch(url, {
    method: 'PUT',
    headers: { 'Content-Type': contentType },
    body: data,
  });
  if (!res.ok) {
    throw new ApiError(res.status, undefined);
  }
  return res;
};

/** Open GENAI の PUT /files 応答（個人情報警告）を JSON として読む。 */
export const readUploadPutJson = async (res: Response): Promise<UploadPutResponse> => {
  try {
    const data = (await res.clone().json()) as UploadPutResponse;
    return data && typeof data === 'object' ? data : {};
  } catch {
    return {};
  }
};
