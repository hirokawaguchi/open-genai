import { useCallback, useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import { getIdToken, refreshSession } from '@/local/localAuth';
import type { KouyoubunCase, KouyoubunConfig, KouyoubunKind, KouyoubunProfile } from './types';

const errorMessage = (e: unknown, fallback: string): string => {
  if (e instanceof ApiError) {
    const data = e.data as { error?: string } | undefined;
    if (data?.error) return data.error;
  }
  return fallback;
};

export const useKouyoubunConfig = () => {
  const { data, isLoading } = useSWR<KouyoubunConfig>(
    'kouyoubun/config',
    async () => {
      try {
        return await teamApiFetcher<KouyoubunConfig>('kouyoubun/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as KouyoubunConfig | undefined;
          return {
            enabled: false,
            error: body?.error || errorMessage(e, '公用文点検サービスに接続できません'),
          };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return { config: data, isLoading, unavailable: data?.enabled === false };
};

const putFile = async (id: string, file: File): Promise<KouyoubunCase> => {
  const base = String(import.meta.env.VITE_APP_TEAM_ACCESS_CONTROL_API_ENDPOINT || '').replace(
    /\/$/,
    '',
  );
  const send = async (retried: boolean): Promise<KouyoubunCase> => {
    const form = new FormData();
    form.append('file', file);
    const token = await getIdToken();
    const res = await fetch(`${base}/kouyoubun/cases/${id}/source`, {
      method: 'PUT',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      body: form,
    });
    if (res.status === 401 && !retried && (await refreshSession())) {
      return send(true);
    }
    const data = (await res.json().catch(() => ({}))) as KouyoubunCase & { error?: string };
    if (!res.ok) {
      throw new ApiError(res.status, data);
    }
    return data;
  };
  return send(false);
};

export const useKouyoubunList = (enabled: boolean) => {
  const { data, mutate, isLoading } = useSWR<KouyoubunCase[]>(
    enabled ? 'kouyoubun/cases' : null,
    () => teamApiFetcher<KouyoubunCase[]>('kouyoubun/cases'),
    { revalidateOnFocus: false },
  );
  return { items: data ?? [], mutate, isLoading };
};

export const useKouyoubunActions = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const createCase = useCallback(async (title: string) => {
    setError('');
    try {
      const res = await teamApi.post<KouyoubunCase>('kouyoubun/cases', { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件を作成できませんでした'));
      return null;
    }
  }, []);

  const rename = useCallback(async (id: string, title: string) => {
    setError('');
    try {
      const res = await teamApi.patch<KouyoubunCase>(`kouyoubun/cases/${id}`, { title });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件名を保存できませんでした'));
      return null;
    }
  }, []);

  const open = useCallback(async (id: string) => {
    setError('');
    try {
      const res = await teamApi.get<KouyoubunCase>(`kouyoubun/cases/${id}`);
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '案件を開けませんでした'));
      return null;
    }
  }, []);

  const savePaste = useCallback(async (id: string, text: string) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.put<KouyoubunCase>(`kouyoubun/cases/${id}/source`, {
        text,
        sourceName: '貼り付け',
      });
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '本文を保存できませんでした'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const saveFile = useCallback(async (id: string, file: File) => {
    setBusy(true);
    setError('');
    try {
      return await putFile(id, file);
    } catch (e) {
      setError(errorMessage(e, 'ファイルを保存できませんでした'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const inspect = useCallback(
    async (id: string, profile: KouyoubunProfile, noKanji: boolean, kind: KouyoubunKind) => {
      setBusy(true);
      setError('');
      try {
        const res = await teamApi.post<KouyoubunCase>(`kouyoubun/cases/${id}/inspect`, {
          profile,
          noKanji,
          kind,
        });
        return res.data;
      } catch (e) {
        setError(errorMessage(e, '点検に失敗しました'));
        return null;
      } finally {
        setBusy(false);
      }
    },
    [],
  );

  const fix = useCallback(async (id: string) => {
    setBusy(true);
    setError('');
    try {
      const res = await teamApi.post<KouyoubunCase>(`kouyoubun/cases/${id}/fix`);
      return res.data;
    } catch (e) {
      setError(errorMessage(e, '機械修正に失敗しました'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const remove = useCallback(async (id: string) => {
    setError('');
    try {
      await teamApi.delete(`kouyoubun/cases/${id}`);
      return true;
    } catch (e) {
      setError(errorMessage(e, '削除に失敗しました'));
      return false;
    }
  }, []);

  const download = useCallback(async (id: string, which: 'source' | 'fixed', filename: string) => {
    setError('');
    try {
      const { blob } = await teamApi.getBlob(`kouyoubun/cases/${id}/files/${which}`);
      const url = window.URL.createObjectURL(blob);
      const anchor = document.createElement('a');
      anchor.href = url;
      anchor.download = filename;
      anchor.click();
      window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setError(errorMessage(e, 'ファイルを取り出せませんでした'));
    }
  }, []);

  return {
    busy,
    error,
    createCase,
    rename,
    open,
    savePaste,
    saveFile,
    inspect,
    fix,
    remove,
    download,
  };
};
