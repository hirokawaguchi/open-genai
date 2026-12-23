import useSWR from 'swr';
import { ApiError, teamApiFetcher } from '@/lib/fetcher';

type Config = { enabled?: boolean };

const fetchConfigAvailable = async (path: string): Promise<boolean> => {
  try {
    const data = await teamApiFetcher<Config>(path);
    return data.enabled === true;
  } catch (e) {
    if (e instanceof ApiError && (e.status === 502 || e.status === 503)) {
      return false;
    }
    return false;
  }
};

/**
 * Compose profile 任意起動アプリが利用可能か。
 * 未起動（502/503 / enabled=false）は非表示。取得前も出さない（ちらつき防止）。
 */
const useOptionalAppAvailable = (path: string): boolean => {
  const { data } = useSWR<boolean>(
    ['optional-app-available', path],
    () => fetchConfigAvailable(path),
    {
      suspense: false,
      revalidateOnFocus: false,
      refreshInterval: 60_000,
      shouldRetryOnError: false,
    },
  );
  return data === true;
};

export const useDoccheckAvailable = (): boolean => useOptionalAppAvailable('doccheck/config');

export const useDocdiffAvailable = (): boolean => useOptionalAppAvailable('docdiff/config');

export const useHoikuAvailable = (): boolean => useOptionalAppAvailable('hoiku/config');
export const useKouyoubunAvailable = (): boolean => useOptionalAppAvailable('kouyoubun/config');

export const usePatchformAvailable = (): boolean => useOptionalAppAvailable('patchform/config');

export const useLedgerAvailable = (): boolean => useOptionalAppAvailable('ledger/config');

export const useProcuretechAvailable = (): boolean =>
  useOptionalAppAvailable('procuretech-navigator/config');

export const useProcuretechEditorAvailable = (): boolean =>
  useOptionalAppAvailable('procuretech-editor/config');

export const useNotebookAvailable = (): boolean => useOptionalAppAvailable('notebook/config');

export const useSshAvailable = (): boolean => useOptionalAppAvailable('ssh/config');

export const useBrowserAvailable = (): boolean => useOptionalAppAvailable('browser/config');

export const useSengokuAvailable = (): boolean => useOptionalAppAvailable('sengoku/config');

export const useBudgetAvailable = (): boolean => useOptionalAppAvailable('budget/config');

export const useMailAvailable = (): boolean => useOptionalAppAvailable('mail/config');

export const useTalkAvailable = (): boolean => useOptionalAppAvailable('talk/config');

export const useCalendarAvailable = (): boolean => useOptionalAppAvailable('calendar/config');

export const useWorldmonitorAvailable = (): boolean =>
  useOptionalAppAvailable('worldmonitor/config');

export const useOfficeAvailable = (): boolean => useOptionalAppAvailable('office/config');

export const useProcuretechGenerateAvailable = (): boolean =>
  useOptionalAppAvailable('procuretech-generate/config');

export const useNishukanAvailable = (): boolean => useOptionalAppAvailable('nishukan/config');

export const useTasklogAvailable = (): boolean => useOptionalAppAvailable('tasklog/config');

export const useLmsAvailable = (): boolean => useOptionalAppAvailable('lms/config');
