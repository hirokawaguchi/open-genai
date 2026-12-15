import { useCallback, useRef, useState } from 'react';
import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import type {
  AccountInput,
  ChatTurn,
  MailAccount,
  MailConfig,
  MailDraft,
  MailFolder,
  MailListItem,
  MailMessage,
} from './types';

/** 開いたままの一覧を、この間隔で IMAP から取り直す。接続は都度開いて閉じる。 */
const LIST_REFRESH_MS = 3 * 60 * 1000;

export const errorMessage = (error: unknown, fallback: string): string => {
  if (error instanceof ApiError) {
    const data = error.data as { error?: string } | undefined;
    if (data?.error) {
      return data.error;
    }
  }
  return fallback;
};

export const useMailConfig = () => {
  const { data, error, isLoading } = useSWR<MailConfig>(
    'mail/config',
    async () => {
      try {
        return await teamApiFetcher<MailConfig>('mail/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as MailConfig | undefined;
          return {
            enabled: false,
            error: body?.error || errorMessage(e, 'メールサービスに接続できません'),
          };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    config: data,
    isLoading,
    unavailable: Boolean(error) || data?.enabled === false,
  };
};

export const useMailAccounts = (enabled: boolean) => {
  const { data, error, isLoading, mutate } = useSWR<{ accounts: MailAccount[] }>(
    enabled ? 'mail/accounts' : null,
    teamApiFetcher,
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    accounts: data?.accounts ?? [],
    isLoading,
    error: error ? errorMessage(error, 'アカウントを読み込めませんでした') : '',
    mutate,
  };
};

export const useMailFolders = (accountId: string) => {
  const { data, error, isLoading, mutate } = useSWR<{ folders: MailFolder[] }>(
    accountId ? `mail/accounts/${accountId}/folders` : null,
    teamApiFetcher,
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    folders: data?.folders ?? [],
    isLoading,
    error: error ? errorMessage(error, 'フォルダを読み込めませんでした') : '',
    mutate,
  };
};

export const useMailList = (accountId: string, folder: string, query: string, offset: number) => {
  const key = accountId
    ? ['mail-messages', accountId, folder, query, String(offset)]
    : null;
  const { data, error, isLoading, mutate } = useSWR<{
    messages: MailListItem[];
    total: number;
    offset: number;
  }>(
    key,
    () =>
      teamApi
        .get<{ messages: MailListItem[]; total: number; offset: number }>(
          `mail/accounts/${accountId}/messages`,
          { params: { folder, q: query, offset } },
        )
        .then((res) => res.data),
    { revalidateOnFocus: false, shouldRetryOnError: false, refreshInterval: LIST_REFRESH_MS },
  );
  return {
    messages: data?.messages ?? [],
    total: data?.total ?? 0,
    isLoading,
    error: error ? errorMessage(error, 'メール一覧を読み込めませんでした') : '',
    mutate,
  };
};

export const useMailMessage = (accountId: string, folder: string, uid: string) => {
  const key = accountId && uid ? ['mail-message', accountId, folder, uid] : null;
  const { data, error, isLoading, mutate } = useSWR<{ message: MailMessage }>(
    key,
    () =>
      teamApi
        .get<{ message: MailMessage }>(`mail/accounts/${accountId}/messages/${uid}`, {
          params: { folder },
        })
        .then((res) => res.data),
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    message: data?.message ?? null,
    isLoading,
    error: error ? errorMessage(error, 'メールを読み込めませんでした') : '',
    mutate,
  };
};

export const useMailActions = () => {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState('');
  const [downloaded, setDownloaded] = useState('');
  const downloadingRef = useRef('');

  const run = useCallback(async <T>(work: () => Promise<T>, fallback: string): Promise<T | null> => {
    setBusy(true);
    setError('');
    try {
      return await work();
    } catch (e) {
      setError(errorMessage(e, fallback));
      return null;
    } finally {
      setBusy(false);
    }
  }, []);

  const saveAccount = useCallback(
    (input: AccountInput, accountId?: string) =>
      run(async () => {
        const path = accountId ? `mail/accounts/${accountId}` : 'mail/accounts';
        const body = { ...input, password: input.password || undefined };
        const res = accountId
          ? await teamApi.patch<{ account: MailAccount }>(path, body)
          : await teamApi.post<{ account: MailAccount }>(path, body);
        return res.data.account;
      }, 'アカウントを保存できませんでした'),
    [run],
  );

  const removeAccount = useCallback(
    (accountId: string) =>
      run(async () => {
        await teamApi.delete(`mail/accounts/${accountId}`);
        return true;
      }, 'アカウントを削除できませんでした'),
    [run],
  );

  const testAccount = useCallback(
    (accountId: string) =>
      run(
        () =>
          teamApi
            .post<{ imap: boolean; smtp: boolean; imapError: string; smtpError: string }>(
              `mail/accounts/${accountId}/test`,
              {},
            )
            .then((res) => res.data),
        '接続を確認できませんでした',
      ),
    [run],
  );

  const setFlags = useCallback(
    (accountId: string, folder: string, uid: string, flags: { seen?: boolean; flagged?: boolean }) =>
      run(async () => {
        await teamApi.post(`mail/accounts/${accountId}/messages/${uid}/flags`, { folder, ...flags });
        return true;
      }, 'フラグを更新できませんでした'),
    [run],
  );

  const removeMessage = useCallback(
    (accountId: string, folder: string, uid: string) =>
      run(async () => {
        await teamApi.delete(`mail/accounts/${accountId}/messages/${uid}`, undefined, {
          params: { folder },
        });
        return true;
      }, 'メールを削除できませんでした'),
    [run],
  );

  const sendMail = useCallback(
    (accountId: string, draft: MailDraft, attachmentKeys: string[] = []) =>
      run(async () => {
        await teamApi.post(`mail/accounts/${accountId}/send`, {
          to: draft.to,
          cc: draft.cc,
          bcc: draft.bcc,
          subject: draft.subject,
          body: draft.body,
          inReplyTo: draft.inReplyTo,
          references: draft.references,
          attachments: attachmentKeys.map((key) => ({ key })),
        });
        return true;
      }, 'メールを送信できませんでした'),
    [run],
  );

  const ask = useCallback(
    (
      accountId: string,
      folder: string,
      uid: string,
      messages: ChatTurn[],
      draft: MailDraft | null,
    ) =>
      run(
        () =>
          teamApi
            .post<{ text: string }>(`mail/accounts/${accountId}/chat`, {
              folder,
              uid,
              messages,
              draft,
            })
            .then((res) => res.data.text),
        'チャットの応答を取得できませんでした',
      ),
    [run],
  );

  const downloadAttachment = useCallback(
    async (accountId: string, folder: string, uid: string, index: number, filename: string) => {
      const key = `${uid}:${index}`;
      if (downloadingRef.current) return;
      downloadingRef.current = key;
      setDownloading(key);
      setDownloaded('');
      setError('');
      try {
        const res = await teamApi.getBlob(
          `mail/accounts/${accountId}/messages/${uid}/attachments/${index}`,
          { params: { folder } },
        );
        const url = URL.createObjectURL(res.blob);
        const link = document.createElement('a');
        link.href = url;
        link.download = filename || 'attachment';
        link.click();
        window.setTimeout(() => URL.revokeObjectURL(url), 1000);
        setDownloaded(key);
      } catch (e) {
        setError(errorMessage(e, '添付ファイルを取得できませんでした'));
      } finally {
        downloadingRef.current = '';
        setDownloading('');
      }
    },
    [],
  );

  return {
    busy,
    downloading,
    downloaded,
    error,
    setError,
    saveAccount,
    removeAccount,
    testAccount,
    setFlags,
    removeMessage,
    sendMail,
    ask,
    downloadAttachment,
  };
};
