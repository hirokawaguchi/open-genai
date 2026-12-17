import { useCallback, useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import { getIdToken, refreshSession } from '@/local/localAuth';
import type {
  DocdiffConfig,
  DocdiffOptions,
  DocdiffRelease,
  DocdiffResult,
  DocdiffSummary,
} from './types';

const errorMessage = (e: unknown, fallback: string): string => {
  if (e instanceof ApiError) {
    const data = e.data as { error?: string } | undefined;
    if (data?.error) return data.error;
  }
  return fallback;
};

export const useDocdiffConfig = () => {
  const { data, isLoading } = useSWR<DocdiffConfig>(
    'docdiff/config',
    async () => {
      try {
        return await teamApiFetcher<DocdiffConfig>('docdiff/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as DocdiffConfig | undefined;
          return {
            enabled: false,
            error: body?.error || errorMessage(e, '文書比較サービスに接続できません'),
          };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return { config: data, isLoading, unavailable: data?.enabled === false };
};

const postFiles = async (
  id: string,
  oldFile: File,
  newFile: File,
  options: DocdiffOptions,
): Promise<DocdiffResult> => {
  const base = String(import.meta.env.VITE_APP_TEAM_ACCESS_CONTROL_API_ENDPOINT || '').replace(
    /\/$/,
    '',
  );
  const send = async (retried: boolean): Promise<DocdiffResult> => {
    const form = new FormData();
    form.append('old', oldFile);
    form.append('new', newFile);
    form.append('ignoreNumbering', options.ignoreNumbering ? '1' : '0');
    form.append('wordRevisions', options.wordRevisions);
    form.append('includeChrome', options.includeChrome ? '1' : '0');
    const token = await getIdToken();
    const res = await fetch(`${base}/docdiff/comparisons/${id}/run`, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (res.status === 401 && !retried && (await refreshSession())) {
      return send(true);
    }
    const data = (await res.json().catch(() => ({}))) as DocdiffResult & { error?: string };
    if (!res.ok) {
      throw new ApiError(res.status, data);
    }
    return data;
  };
  return send(false);
};

export const useDocdiffList = (enabled: boolean) => {
  const { data, mutate, isLoading } = useSWR<DocdiffSummary[]>(
    enabled ? 'docdiff/comparisons' : null,
    () => teamApiFetcher<DocdiffSummary[]>('docdiff/comparisons'),
    { revalidateOnFocus: false },
  );
  return { items: data ?? [], mutate, isLoading };
};

export const useDocdiffActions = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const createCase = useCallback(async (title: string) => {
    setError('');
    try {
      const res = await teamApi.post<DocdiffResult>('docdiff/comparisons', { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件を作成できませんでした'));
      return null;
    }
  }, []);

  const rename = useCallback(async (id: string, title: string) => {
    setError('');
    try {
      const res = await teamApi.patch<DocdiffResult>(`docdiff/comparisons/${id}`, { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件名を保存できませんでした'));
      return null;
    }
  }, []);

  const run = useCallback(
    async (id: string, oldFile: File, newFile: File, options: DocdiffOptions) => {
      setBusy(true);
      setError('');
      try {
        return await postFiles(id, oldFile, newFile, options);
      } catch (e) {
        setError(errorMessage(e, '比較に失敗しました'));
        return null;
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  const rerun = useCallback(async (id: string, options: DocdiffOptions) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.post<DocdiffResult>(`docdiff/comparisons/${id}/rerun`, options);
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '比較のやり直しに失敗しました'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const remove = useCallback(async (id: string) => {
    setError('');
    try {
      await teamApi.delete(`docdiff/comparisons/${id}`);
      return true;
    } catch (e) {
      setError(errorMessage(e, '削除に失敗しました'));
      return false;
    }
  }, []);

  const judge = useCallback(async (id: string) => {
    try {
      const res = await teamApi.post<DocdiffResult>(`docdiff/comparisons/${id}/judge`);
      return res.data;
    } catch {
      return null;
    }
  }, []);

  const open = useCallback(async (id: string) => {
    setError('');
    try {
      const res = await teamApi.get<DocdiffResult>(`docdiff/comparisons/${id}`);
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '比較を開けませんでした'));
      return null;
    }
  }, []);

  const downloadFile = useCallback(async (id: string, side: 'old' | 'new', filename: string) => {
    setError('');
    try {
      const { blob } = await teamApi.getBlob(`docdiff/comparisons/${id}/files/${side}`);
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename || 'document';
      anchor.click();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(errorMessage(e, 'ファイルを取り出せませんでした'));
    }
  }, []);

  const saveRelease = useCallback(
    async (
      id: string,
      release: DocdiffRelease & { decisions?: { id: string; adopted: boolean }[] },
    ) => {
      setError('');
      try {
        const res = await teamApi.patch<DocdiffResult>(`docdiff/comparisons/${id}/release`, release);
        return res.data;
      } catch (e) {
        setError(errorMessage(e, '改版の内容を保存できませんでした'));
        return null;
      }
    },
    [],
  );

  const download = useCallback(async (id: string) => {
    setError('');
    try {
      const { blob } = await teamApi.getBlob(`docdiff/comparisons/${id}/export`);
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = '改版履歴.xlsx';
      anchor.click();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(errorMessage(e, '改版履歴の書き出しに失敗しました'));
    }
  }, []);

  return {
    busy,
    error,
    createCase,
    rename,
    run,
    rerun,
    remove,
    open,
    download,
    downloadFile,
    saveRelease,
    judge,
  };
};
