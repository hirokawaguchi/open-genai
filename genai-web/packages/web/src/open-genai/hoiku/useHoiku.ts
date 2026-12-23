import { useCallback, useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import { getIdToken, refreshSession } from '@/local/localAuth';
import type { HoikuCase, HoikuConfig, HoikuMapping, HoikuSummary } from './types';

const errorMessage = (e: unknown, fallback: string): string => {
  if (e instanceof ApiError) {
    const data = e.data as { error?: string } | undefined;
    if (data?.error) return data.error;
  }
  return fallback;
};

export const useHoikuConfig = () => {
  const { data, isLoading } = useSWR<HoikuConfig>(
    'hoiku/config',
    async () => {
      try {
        return await teamApiFetcher<HoikuConfig>('hoiku/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as HoikuConfig | undefined;
          return {
            enabled: false,
            error: body?.error || errorMessage(e, '保育所入所選考サービスに接続できません'),
          };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return { config: data, isLoading, unavailable: data?.enabled === false };
};

const postFile = async (id: string, kind: string, file: File): Promise<HoikuCase> => {
  const base = String(import.meta.env.VITE_APP_TEAM_ACCESS_CONTROL_API_ENDPOINT || '').replace(
    /\/$/,
    '',
  );
  const send = async (retried: boolean): Promise<HoikuCase> => {
    const form = new FormData();
    form.append('kind', kind);
    form.append('file', file);
    const token = await getIdToken();
    const res = await fetch(`${base}/hoiku/cases/${id}/files`, {
      method: 'POST',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (res.status === 401 && !retried && (await refreshSession())) {
      return send(true);
    }
    const data = (await res.json().catch(() => ({}))) as HoikuCase & { error?: string };
    if (!res.ok) {
      throw new ApiError(res.status, data);
    }
    return data;
  };
  return send(false);
};

export const useHoikuList = (enabled: boolean) => {
  const { data, mutate, isLoading } = useSWR<HoikuSummary[]>(
    enabled ? 'hoiku/cases' : null,
    () => teamApiFetcher<HoikuSummary[]>('hoiku/cases'),
    { revalidateOnFocus: false },
  );
  return { items: data ?? [], mutate, isLoading };
};

export const useHoikuActions = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const createCase = useCallback(async (title: string) => {
    setError('');
    try {
      const res = await teamApi.post<HoikuCase>('hoiku/cases', { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件を作成できませんでした'));
      return null;
    }
  }, []);

  const rename = useCallback(async (id: string, title: string) => {
    setError('');
    try {
      const res = await teamApi.patch<HoikuCase>(`hoiku/cases/${id}`, { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件名を保存できませんでした'));
      return null;
    }
  }, []);

  const open = useCallback(async (id: string) => {
    setError('');
    try {
      return await teamApiFetcher<HoikuCase>(`hoiku/cases/${id}`);
    } catch (e) {
      setError(errorMessage(e, '案件を開けませんでした'));
      return null;
    }
  }, []);

  const remove = useCallback(async (id: string) => {
    setError('');
    try {
      await teamApi.delete(`hoiku/cases/${id}`);
      return true;
    } catch (e) {
      setError(errorMessage(e, '案件を削除できませんでした'));
      return false;
    }
  }, []);

  const upload = useCallback(async (id: string, kind: string, file: File) => {
    setBusy(true);
    setError('');
    try {
      return await postFile(id, kind, file);
    } catch (e) {
      setError(errorMessage(e, 'ファイルを保存できませんでした'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const loadSample = useCallback(async (id: string) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.post<HoikuCase>(`hoiku/cases/${id}/sample`, {});
      return res.data;
    } catch (e) {
      setError(errorMessage(e, 'デモデータを入れられませんでした'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const saveMapping = useCallback(async (id: string, mapping: HoikuMapping) => {
    setError('');
    try {
      const res = await teamApi.post<HoikuCase>(`hoiku/cases/${id}/mapping`, { mapping });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '項目名を保存できませんでした'));
      return null;
    }
  }, []);

  const validate = useCallback(async (id: string) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.post<HoikuCase>(`hoiku/cases/${id}/validate`, {});
      return res.data;
    } catch (e) {
      setError(errorMessage(e, 'データ確認に失敗しました'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const match = useCallback(async (id: string) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.post<HoikuCase>(`hoiku/cases/${id}/match`, {});
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '選考に失敗しました'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const download = useCallback(async (id: string, kind: string, filename: string) => {
    setError('');
    try {
      const { blob } = await teamApi.getBlob(`hoiku/cases/${id}/files/${kind}`);
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(errorMessage(e, 'ファイルを保存できませんでした'));
    }
  }, []);

  return {
    busy,
    error,
    createCase,
    rename,
    open,
    remove,
    upload,
    loadSample,
    saveMapping,
    validate,
    match,
    download,
  };
};
