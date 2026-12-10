import { useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import type { NishukanIssue } from '@/open-genai/nishukan/types';
import type { TasklogHome, TasklogIssue, TasklogWikiPage } from './types';

const errorMessage = (e: unknown, fallback: string): string => {
  if (e instanceof ApiError) {
    const data = e.data as { error?: string } | undefined;
    if (data?.error) {
      return data.error;
    }
  }
  return fallback;
};

export const useTasklogConfig = () => {
  const { data, isLoading } = useSWR<{ enabled?: boolean; error?: string }>(
    'tasklog/config',
    async () => {
      try {
        return await teamApiFetcher<{ enabled?: boolean; error?: string }>('tasklog/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const data = e.data as { error?: string } | undefined;
          return { enabled: false, error: data?.error };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    isLoading,
    unavailable: data?.enabled === false,
    error: data?.error,
  };
};

export const useTasklogHome = (teamId: string | null, enabled = true) => {
  const key = !enabled
    ? null
    : teamId
      ? `tasklog/home?teamId=${encodeURIComponent(teamId)}`
      : 'tasklog/home';
  const { data, error, isLoading, mutate } = useSWR<TasklogHome>(key, teamApiFetcher, {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  return {
    home: data,
    isLoading,
    loadError: error ? errorMessage(error, '台帳を読み込めませんでした。') : null,
    mutate,
  };
};

export const useTasklogActions = () => {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const run = async <T>(work: () => Promise<T>): Promise<T | null> => {
    setBusy(true);
    setError(null);
    try {
      return await work();
    } catch (e) {
      setError(errorMessage(e, '保存できませんでした。'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  return {
    error,
    busy,
    createProject: (body: Record<string, unknown>) =>
      run(() => teamApi.post('tasklog/projects', body).then((r) => r.data)),
    updateProject: (projectId: string, body: Record<string, unknown>) =>
      run(() => teamApi.patch(`tasklog/projects/${projectId}`, body).then((r) => r.data)),
    deleteProject: (projectId: string) =>
      run(() => teamApi.delete(`tasklog/projects/${projectId}`).then((r) => r.data)),
    addMember: (projectId: string, userId: string, role: string) =>
      run(() =>
        teamApi.post(`tasklog/projects/${projectId}/members`, { userId, role }).then((r) => r.data),
      ),
    createIssue: (body: Record<string, unknown>) =>
      run(() => teamApi.post<TasklogIssue>('tasklog/issues', body).then((r) => r.data)),
    updateIssue: (issueId: string, body: Record<string, unknown>) =>
      run(() =>
        teamApi.patch<TasklogIssue>(`tasklog/issues/${issueId}`, body).then((r) => r.data),
      ),
    materialize: (issueId: string) =>
      run(() => teamApi.post<TasklogIssue>(`tasklog/issues/${issueId}/work`).then((r) => r.data)),
    setCheck: (issueId: string, checkId: string, done: boolean) =>
      run(() =>
        teamApi
          .post<NishukanIssue>(`tasklog/issues/${issueId}/checks/${checkId}`, { done })
          .then((r) => r.data),
      ),
    appointChief: (teamId: string, userId: string) =>
      run(() => teamApi.put(`tasklog/teams/${teamId}/chief`, { userId }).then((r) => r.data)),
    setHeadcount: (teamId: string, headcount: number) =>
      run(() =>
        teamApi.put(`tasklog/teams/${teamId}/headcount`, { headcount }).then((r) => r.data),
      ),
    setVacation: (teamId: string, timeboxStart: string, size: number) =>
      run(() =>
        teamApi
          .put(`tasklog/teams/${teamId}/vacation`, { timeboxStart, size })
          .then((r) => r.data),
      ),
    createTemplate: (body: Record<string, unknown>) =>
      run(() => teamApi.post('tasklog/templates', body).then((r) => r.data)),
    arrive: (templateId: string, title?: string) =>
      run(() =>
        teamApi
          .post<NishukanIssue>(`tasklog/templates/${templateId}/arrivals`, title ? { title } : {})
          .then((r) => r.data),
      ),
    receiptKey: (templateId: string) =>
      run(() =>
        teamApi
          .post<{ receiptKey: string }>(`tasklog/templates/${templateId}/receipt-key`, {})
          .then((r) => r.data),
      ),
    removeWork: (issueId: string) =>
      run(() => teamApi.delete(`tasklog/issues/${issueId}`).then((r) => r.data)),
    comment: (issueId: string, body: string) =>
      run(() =>
        teamApi
          .post<TasklogIssue>(`tasklog/issues/${issueId}/comments`, { body })
          .then((r) => r.data),
      ),
    createWiki: (projectId: string, body: Record<string, unknown>) =>
      run(() =>
        teamApi
          .post<TasklogWikiPage>(`tasklog/projects/${projectId}/wiki`, body)
          .then((r) => r.data),
      ),
    updateWiki: (pageId: string, body: Record<string, unknown>) =>
      run(() =>
        teamApi.patch<TasklogWikiPage>(`tasklog/wiki/${pageId}`, body).then((r) => r.data),
      ),
    deleteWiki: (pageId: string) =>
      run(() => teamApi.delete(`tasklog/wiki/${pageId}`).then((r) => r.data)),
  };
};

export type TasklogDraft = {
  completionText?: string;
  checks?: string[];
  body?: string;
  titles?: string[];
};

export const useTasklogDraft = () => {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const draft = async (
    kind: 'completion' | 'detail' | 'titles' | 'wiki',
    fields: { title?: string; hint?: string; body?: string },
  ): Promise<TasklogDraft | null> => {
    setBusy(true);
    setError(null);
    try {
      const response = await teamApi.post<TasklogDraft>('tasklog/draft', { kind, ...fields });
      return response.data;
    } catch (e) {
      setError(errorMessage(e, '案を出せませんでした。'));
      return null;
    } finally {
      setBusy(false);
    }
  };

  return { draft, busy, error };
};

export const useTasklogWiki = (projectId: string | null, enabled = true) => {
  const key = enabled && projectId ? `tasklog/projects/${projectId}/wiki` : null;
  const { data, error, isLoading, mutate } = useSWR<{ pages: TasklogWikiPage[] }>(
    key,
    teamApiFetcher,
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    pages: data?.pages ?? [],
    isLoading,
    loadError: error ? errorMessage(error, 'Wiki を読み込めませんでした。') : null,
    mutate,
  };
};
