import useSWR from 'swr';
import { ApiError, teamApi } from '@/lib/fetcher';
import { parseDownloadFilename } from '@/open-genai/procuretech/format';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import type {
  AnalysisProposal,
  AnalysisRequest,
  AnalysisResult,
  Asset,
  CleaningPreview,
  CleaningRequest,
  DatasetDetail,
  DatasetPage,
  DatasetQuery,
  NaturalSearchResult,
  OpenDataConfig,
  Resource,
  TrialEvent,
} from './types';

const BASE = 'open-data';
const CONFIG_PATH = `${BASE}/config`;
const ASSETS_PATH = `${BASE}/assets`;
const readOptions = { suspense: false, revalidateOnFocus: false, shouldRetryOnError: false };
const forScope = (scope?: string) =>
  scope ? { headers: { 'X-Open-Data-Scope': scope } } : undefined;

export const openDataError = (error: unknown) => {
  if (error instanceof ApiError) {
    if (error.status === 401) return 'ログインが必要です。ログインし直してください。';
    if (error.status === 403) return 'この操作を行う権限がありません。';
    if (error.status === 502 || error.status === 503 || error.status === 504)
      return 'オープンデータサービスを利用できません。時間をおいて再度お試しください。';
    if (error.status === 400 || error.status === 422)
      return '入力内容と選択した項目を確認してください。';
    if (error.status === 404) return '指定したデータが見つかりません。選び直してください。';
    if (error.status === 409) return 'データや設定が変わりました。内容を読み込み直してください。';
    if (error.status === 429) return '操作が集中しています。少し待ってから再度お試しください。';
  }
  return '処理を完了できませんでした。時間をおいて再度お試しください。';
};

export const useOpenDataConfig = () => {
  const { activeTenantId, isLoading } = useMyTenants();
  return useSWR<OpenDataConfig, unknown, readonly [string, string] | null>(
    isLoading ? null : ([CONFIG_PATH, activeTenantId ?? ''] as const),
    ([path, scope]) => teamApi.get<OpenDataConfig>(path, forScope(scope)).then((res) => res.data),
    { ...readOptions, refreshInterval: 60_000 },
  );
};

/** 任意起動アプリのため、取得前・停止中・権限エラー時はナビゲーションに出さない。 */
export const useOpenDataAvailable = (): boolean => {
  const { data, error } = useOpenDataConfig();
  return !error && data?.enabled === true;
};

export const useOpenDataDatasets = (query: DatasetQuery, offset: number, limit: number) => {
  const { activeTenantId } = useMyTenants();
  return useSWR<DatasetPage, unknown, readonly [string, DatasetQuery, number, number, string]>(
    [`${BASE}/datasets`, query, offset, limit, activeTenantId ?? ''] as const,
    ([path, filters, start, size, scope]) =>
      teamApi
        .get<DatasetPage>(path, {
          ...forScope(scope),
          params: {
            q: filters.q || undefined,
            category: filters.category || undefined,
            format: filters.format || undefined,
            year: filters.year || undefined,
            normalized: filters.normalized,
            offset: start,
            limit: size,
          },
        })
        .then((response) => response.data),
    readOptions,
  );
};

export const useOpenDataDataset = (id: string, offset: number, limit: number) => {
  const { activeTenantId } = useMyTenants();
  return useSWR<DatasetDetail, unknown, readonly [string, number, number, string] | null>(
    id
      ? ([
          `${BASE}/datasets/${encodeURIComponent(id)}`,
          offset,
          limit,
          activeTenantId ?? '',
        ] as const)
      : null,
    ([path, resourceOffset, resourceLimit, scope]) =>
      teamApi
        .get<DatasetDetail>(path, { ...forScope(scope), params: { resourceOffset, resourceLimit } })
        .then((res) => res.data),
    readOptions,
  );
};

export const useOpenDataAssets = (enabled: boolean) => {
  const { activeTenantId } = useMyTenants();
  return useSWR<{ items: Asset[] }, unknown, readonly [string, string] | null>(
    enabled ? ([ASSETS_PATH, activeTenantId ?? ''] as const) : null,
    ([path, scope]) =>
      teamApi.get<{ items: Asset[] }>(path, forScope(scope)).then((res) => res.data),
    readOptions,
  );
};

const post = <T>(path: string, body: unknown, scope?: string) =>
  teamApi.post<T>(`${BASE}/${path}`, body, forScope(scope)).then((response) => response.data);

export const searchCatalogNaturally = (question: string, scope?: string) =>
  post<NaturalSearchResult>('catalog/search', { question }, scope);

export const proposeAnalysis = (resourceId: string, question: string, scope?: string) =>
  post<AnalysisProposal>('analysis/propose', { resourceId, question }, scope);

export const runAnalysis = (request: AnalysisRequest, scope?: string) =>
  post<AnalysisResult>('analysis/run', request, scope);

export const previewCleaning = (request: CleaningRequest, scope?: string) =>
  post<CleaningPreview>('cleaning/preview', request, scope);

export const recordTrial = (event: TrialEvent, scope?: string) =>
  post<unknown>('trial/events', event, scope);

export const saveOpenDataBlob = (blob: Blob, filename: string) => {
  const objectUrls = URL;
  const url = objectUrls.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  try {
    document.body.append(link);
    link.click();
  } finally {
    link.remove();
    window.setTimeout(() => objectUrls.revokeObjectURL(url), 1000);
  }
};

export const downloadResource = async (resource: Resource, scope?: string) => {
  const { blob, disposition } = await teamApi.getBlob(
    `${BASE}/resources/${encodeURIComponent(resource.id)}/file`,
    forScope(scope),
  );
  const extension = resource.format.toLowerCase().replace(/[^a-z0-9]/g, '');
  const fallback = extension ? `open-data.${extension}` : 'open-data';
  saveOpenDataBlob(blob, parseDownloadFilename(disposition, fallback));
};

const downloadCsv = async (path: string, body: unknown, filename: string, scope?: string) => {
  const { blob, disposition } = await teamApi.postBlob(`${BASE}/${path}`, body, forScope(scope));
  saveOpenDataBlob(blob, parseDownloadFilename(disposition, filename));
};

export const exportAnalysis = (request: AnalysisRequest, scope?: string) =>
  downloadCsv('analysis/export', request, 'open-data-analysis.csv', scope);

export const exportCleaning = (request: CleaningRequest, confirmation: string, scope?: string) =>
  downloadCsv('cleaning/export', { ...request, confirmation }, 'open-data-cleaned.csv', scope);

export const downloadTrialMetrics = async (scope?: string) => {
  const { blob } = await teamApi.getBlob(`${BASE}/trial/events.csv`, forScope(scope));
  saveOpenDataBlob(blob, 'open-data-trial-events.csv');
};

export const downloadTrialEvidence = async (scope?: string) => {
  const { blob } = await teamApi.getBlob(`${BASE}/trial/evidence.zip`, forScope(scope));
  saveOpenDataBlob(blob, 'open-data-trial-evidence.zip');
};
