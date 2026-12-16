import { useCallback, useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import type {
  TalkBookmark,
  TalkConfig,
  TalkDirectory,
  TalkMessage,
  TalkPii,
  TalkProposal,
  TalkRoom,
  TalkTeams,
} from './types';

export const errorMessage = (error: unknown, fallback: string): string => {
  if (error instanceof ApiError) {
    const data = error.data as { error?: string } | undefined;
    if (data?.error) return data.error;
  }
  return fallback;
};

export const useTalkConfig = () => {
  const { data, error, isLoading } = useSWR<TalkConfig>(
    'talk/config',
    async () => {
      try {
        return await teamApiFetcher<TalkConfig>('talk/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as TalkConfig | undefined;
          return { enabled: false, error: body?.error || errorMessage(e, 'トークに接続できません') };
        }
        throw e;
      }
    },
    { shouldRetryOnError: false },
  );
  return { config: data, error, isLoading };
};

export const useTalkRooms = (enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<{ rooms: TalkRoom[] }>(
    enabled ? 'talk/rooms' : null,
    teamApiFetcher,
    { refreshInterval: 15000, refreshWhenHidden: true },
  );
  return { rooms: data?.rooms ?? [], error, isLoading, mutate };
};

export const useTalkRoom = (roomId: string | null, enabled: boolean) => {
  const { data, error, mutate } = useSWR<{ room: TalkRoom }>(
    enabled && roomId ? `talk/rooms/${roomId}` : null,
    teamApiFetcher,
  );
  return { room: data?.room, error, mutate };
};

export type TalkPresence = {
  typing: { userId: string; displayName: string }[];
  agentComposing: boolean;
  agentSearching?: boolean;
};

export const useTalkPresence = (roomId: string | null, enabled: boolean) => {
  const { data } = useSWR<TalkPresence>(
    enabled && roomId ? `talk/rooms/${roomId}/presence` : null,
    teamApiFetcher,
    { refreshInterval: 2000, refreshWhenHidden: true },
  );
  return data ?? { typing: [], agentComposing: false };
};

export const noteTyping = (roomId: string) =>
  teamApi.post(`talk/rooms/${roomId}/typing`).catch(() => undefined);

export const useTalkMessages = (roomId: string | null, enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<{ messages: TalkMessage[] }>(
    enabled && roomId ? `talk/rooms/${roomId}/messages` : null,
    async (url: string) => {
      const loaded = await teamApiFetcher<{ messages: TalkMessage[] }>(url);
      if (roomId) {
        await teamApi.post(`talk/rooms/${roomId}/read`).catch(() => undefined);
      }
      return loaded;
    },
    { refreshInterval: 5000, refreshWhenHidden: true },
  );
  return { messages: data?.messages ?? [], error, isLoading, mutate };
};

export const useTalkDirectory = (enabled: boolean) => {
  const { data, error, isLoading } = useSWR<TalkDirectory>(
    enabled ? 'talk/directory' : null,
    teamApiFetcher,
  );
  return { members: data?.members ?? [], error, isLoading };
};

export const useTalkTeams = (enabled: boolean) => {
  const { data } = useSWR<TalkTeams>(enabled ? 'talk/teams' : null, teamApiFetcher);
  return data?.teams ?? [];
};

export const useTalkBookmarks = (enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<{ bookmarks: TalkBookmark[] }>(
    enabled ? 'talk/bookmarks' : null,
    teamApiFetcher,
  );
  return { bookmarks: data?.bookmarks ?? [], error, isLoading, mutate };
};

export const useTalkActions = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const run = useCallback(async <T,>(fn: () => Promise<T>): Promise<T | null> => {
    setBusy(true);
    setError('');
    try {
      return await fn();
    } catch (e) {
      setError(errorMessage(e, '操作に失敗しました'));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const createRoom = (name: string, memberIds: { userId: string; displayName: string }[]) =>
    run(() => teamApi.post<{ room: TalkRoom }>('talk/rooms', { name, memberIds }).then((res) => res.data.room));

  const addMember = (roomId: string, userId: string, displayName: string) =>
    run(() =>
      teamApi
        .post<{ room: TalkRoom }>(`talk/rooms/${roomId}/members`, { userId, displayName })
        .then((res) => res.data.room),
    );

  const removeMember = (roomId: string, userId: string) =>
    run(() => teamApi.delete(`talk/rooms/${roomId}/members/${encodeURIComponent(userId)}`));

  const renameRoom = (roomId: string, name: string) =>
    run(() =>
      teamApi
        .patch<{ room: TalkRoom }>(`talk/rooms/${roomId}`, { name })
        .then((res) => res.data.room),
    );

  const setBridge = (roomId: string, gateway: string) =>
    run(() =>
      teamApi
        .post<{ room: TalkRoom }>(`talk/rooms/${roomId}/bridge`, { gateway })
        .then((res) => res.data.room),
    );

  const deleteRoom = (roomId: string) => run(() => teamApi.delete(`talk/rooms/${roomId}`));

  const deleteMessage = (roomId: string, messageId: string) =>
    run(() => teamApi.delete(`talk/rooms/${roomId}/messages/${encodeURIComponent(messageId)}`));

  const addBookmark = (roomId: string, messageId: string) =>
    run(() => teamApi.post('talk/bookmarks', { roomId, messageId }));

  const removeBookmark = (messageId: string) =>
    run(() => teamApi.delete(`talk/bookmarks/${encodeURIComponent(messageId)}`));

  const send = (
    roomId: string,
    body: {
      body?: string;
      stampId?: string;
      mentionIds?: string[];
      files?: { filename: string; mediaType: string; data: string }[];
      webSearch?: boolean;
    },
  ) =>
    run(() =>
      teamApi
        .post<{ message: TalkMessage; agentMessage?: TalkMessage; pii?: TalkPii }>(
          `talk/rooms/${roomId}/messages`,
          body,
        )
        .then((res) => res.data),
    );

  const react = (roomId: string, messageId: string, stampId: string) =>
    run(() => teamApi.post(`talk/rooms/${roomId}/messages/${messageId}/reactions`, { stampId }));

  const confirm = (roomId: string, proposal: TalkProposal, payload: Record<string, unknown>) =>
    run(() =>
      teamApi
        .post<{ performed?: boolean; targetId?: string; error?: string }>(
          `talk/rooms/${roomId}/proposals/${proposal.id}/confirm`,
          { payload },
        )
        .then((res) => res.data),
    );

  const cancel = (roomId: string, proposalId: string) =>
    run(() => teamApi.post(`talk/rooms/${roomId}/proposals/${proposalId}/cancel`));

  return {
    busy,
    error,
    setError,
    createRoom,
    addMember,
    removeMember,
    renameRoom,
    setBridge,
    deleteRoom,
    deleteMessage,
    addBookmark,
    removeBookmark,
    send,
    react,
    confirm,
    cancel,
  };
};
