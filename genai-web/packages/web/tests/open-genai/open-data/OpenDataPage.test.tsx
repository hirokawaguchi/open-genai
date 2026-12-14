import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { ReactNode } from 'react';
import { SWRConfig } from 'swr';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/lib/fetcher';
import { OpenDataPage } from '@/open-genai/open-data/OpenDataPage';
import { useOpenDataAvailable } from '@/open-genai/open-data/useOpenData';

const api = vi.hoisted(() => ({
  get: vi.fn(),
  getBlob: vi.fn(),
  post: vi.fn(),
  postBlob: vi.fn(),
}));
vi.mock('@/lib/fetcher', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/fetcher')>()),
  teamApi: api,
  teamApiFetcher: (url: string) => api.get(url).then((response) => response.data),
}));
vi.mock('@/components/PageTitle', () => ({ PageTitle: () => null }));
vi.mock('@/features/exapp/hooks/useRegisteredAppMeta', () => ({
  useRegisteredAppMeta: (_team: string, _app: string, title: string) => ({ documentTitle: title }),
}));
vi.mock('@/features/exapp/components/ManagedAppHeader', () => ({
  ManagedAppHeader: ({ fallbackTitle }: { fallbackTitle: string }) => <h1>{fallbackTitle}</h1>,
}));
vi.mock('@/layout/LayoutBody', () => ({
  LayoutBody: ({ children }: { children: ReactNode }) => children,
}));
vi.mock('@/open-genai/tenants/useTenants', () => ({
  useMyTenants: () => ({ activeTenantId: 'example-tenant', isLoading: false }),
}));

const source = { sourceUrl: 'https://example.jp/data', version: 'v1', license: 'CC BY 4.0' };
const scope = { headers: { 'X-Open-Data-Scope': 'example-tenant' } };
const resource = {
  id: 'public-csv',
  title: '公開統計 CSV',
  format: 'csv',
  hasFile: true,
  analysisEnabled: true,
};
const workbook = {
  id: 'public-xlsx',
  title: '公開統計 XLSX',
  format: 'xlsx',
  hasFile: true,
  analysisEnabled: false,
};
const dataset = {
  ...source,
  id: 'public',
  title: '公開統計',
  description: '資料の説明',
  resourceCount: 21,
};
const assets = [
  {
    ...source,
    ...resource,
    datasetId: dataset.id,
    columns: [
      { name: 'year', type: 'integer', label: '年度', aggregatable: false },
      { name: 'total', type: 'number', label: '合計値', unit: '人' },
    ],
  },
  { ...source, ...workbook, datasetId: dataset.id, columns: [] },
];

const createUrl = vi.fn((_blob: Blob) => 'blob:https://example.jp/file');
const revokeUrl = vi.fn();
const headerOnlyCsv = new Blob(['1\r\n'], { type: 'text/csv' });

const renderPage = (content: ReactNode = <OpenDataPage />) =>
  render(<SWRConfig value={{ provider: () => new Map() }}>{content}</SWRConfig>);

const Availability = () => <output>{useOpenDataAvailable() ? '利用可能' : '利用不可'}</output>;

const enter = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } });

beforeEach(() => {
  vi.resetAllMocks();
  createUrl.mockReturnValue('blob:https://example.jp/file');
  vi.stubGlobal(
    'URL',
    class extends URL {
      static createObjectURL = createUrl;
      static revokeObjectURL = revokeUrl;
    },
  );
  vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
  api.get.mockImplementation(
    async (path: string, options?: { params: { offset?: number; resourceOffset?: number } }) => {
      if (path === 'open-data/config') return { data: { enabled: true, canExportMetrics: false } };
      if (path === 'open-data/assets') return { data: { items: assets } };
      if (path === 'open-data/datasets/public') {
        const resourceOffset = options?.params.resourceOffset ?? 0;
        const resources = resourceOffset
          ? [resource]
          : [{ ...resource, id: 'outside', title: '公開先のみ', hasFile: false }];
        return { data: { ...dataset, resources, resourceOffset, resourceLimit: 20 } };
      }
      if (path === 'open-data/datasets') {
        const offset = options?.params.offset ?? 0;
        return { data: { items: [dataset], total: 25, offset, limit: 20, version: 'v1' } };
      }
      throw new Error(`Unexpected API path: ${path}`);
    },
  );
  api.getBlob.mockResolvedValue({
    blob: new Blob(['年度,値\n2024,1\n']),
    disposition: 'attachment; filename="approved.csv"',
  });
  api.postBlob.mockResolvedValue({
    blob: headerOnlyCsv,
    disposition: 'attachment; filename="server.csv"',
  });
});

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('OpenDataPage', () => {
  it('submits filters, pages the catalog, and downloads only an approved file using teamApi', async () => {
    renderPage();
    await screen.findByText('公開統計');
    enter('キーワード', ' 公開 ');
    enter('分野', '統計');
    enter('ファイル形式', 'csv');
    enter('年（西暦）', '2024');
    fireEvent.click(screen.getByLabelText('表記ゆれを吸収して検索（全角・半角など）'));
    fireEvent.click(screen.getByRole('button', { name: '検索', exact: true }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('open-data/datasets', {
        ...scope,
        params: {
          q: '公開',
          category: '統計',
          format: 'csv',
          year: '2024',
          normalized: false,
          offset: 0,
          limit: 20,
        },
      }),
    );
    fireEvent.click(await screen.findByRole('button', { name: '次のページ' }));
    await waitFor(() =>
      expect(api.get).toHaveBeenLastCalledWith('open-data/datasets', {
        ...scope,
        params: expect.objectContaining({ q: '公開', offset: 20 }),
      }),
    );
    fireEvent.click(await screen.findByRole('button', { name: '公開統計の詳細' }));
    const sourceLink = await screen.findByRole('link', { name: '出典ページを開く（新しいタブ）' });
    expect(sourceLink.getAttribute('href')).toBe('https://example.jp/data');
    expect(screen.queryByRole('button', { name: /承認済みファイルをダウンロード/ })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '次のファイル一覧' }));
    expect(api.get).toHaveBeenLastCalledWith('open-data/datasets/public', {
      ...scope,
      params: { resourceOffset: 20, resourceLimit: 20 },
    });
    fireEvent.click(await screen.findByRole('button', { name: /承認済みファイルをダウンロード/ }));
    await waitFor(() => expect(createUrl).toHaveBeenCalledWith(expect.any(Blob)));
    expect(api.getBlob).toHaveBeenCalledWith('open-data/resources/public-csv/file', scope);
    await waitFor(() => expect(revokeUrl).toHaveBeenCalledWith('blob:https://example.jp/file'), {
      timeout: 1800,
    });
  });

  it('searches by question, shows real catalog detail and carries the question into analysis', async () => {
    const question = '地域ごとの住民数を折れ線で比べたい';
    api.post.mockResolvedValue({
      data: { items: [dataset], queries: ['人口'], hasMore: false, version: 'v1' },
    });
    renderPage();
    const search = within(await screen.findByRole('region', { name: '自然文で資料を探す' }));
    enter('探したい資料や分析したいこと', question);
    fireEvent.click(search.getByRole('button', { name: '自然文で検索' }));
    expect(await search.findByText('検索に使った語句：人口')).toBeTruthy();
    expect(api.post).toHaveBeenCalledWith('open-data/catalog/search', { question }, scope);
    fireEvent.click(search.getByRole('button', { name: '公開統計の詳細' }));
    expect(await search.findByRole('link', { name: /出典ページ/ })).toHaveProperty(
      'href',
      'https://example.jp/data',
    );
    expect(search.queryByRole('button', { name: /この資料を分析/ })).toBeNull();
    fireEvent.click(search.getByRole('button', { name: '次のファイル一覧' }));
    fireEvent.click(await search.findByRole('button', { name: /この資料を分析/ }));
    const tab = screen.getByRole('tab', { name: '分析' });
    expect(tab.getAttribute('aria-selected')).toBe('true');
    expect(document.activeElement).toBe(tab);
    expect(await screen.findByLabelText('対象ファイル')).toHaveProperty('value', resource.id);
    expect(screen.getByLabelText('自然文で集計案を作る（任意）')).toHaveProperty('value', question);
    expect(api.post).toHaveBeenCalledTimes(1); // No inference or aggregation before confirmation.
  });

  it('leaves keyword search available on natural search failure and supports retry', async () => {
    api.post
      .mockRejectedValueOnce(new ApiError(503, { detail: 'offline' }))
      .mockResolvedValueOnce({ data: { items: [], queries: [], hasMore: false, version: 'v1' } });
    renderPage();
    const search = within(await screen.findByRole('region', { name: '自然文で資料を探す' }));
    enter('探したい資料や分析したいこと', '何がありますか');
    const submit = search.getByRole('button', { name: '自然文で検索' });
    fireEvent.click(submit);
    expect(await search.findByText(/下のキーワード検索も利用できます/)).toBeTruthy();
    expect(screen.getByRole('button', { name: '検索', exact: true })).toHaveProperty(
      'disabled',
      false,
    );
    fireEvent.click(submit);
    expect(await search.findByText(/資料のテーマを特定できませんでした/)).toBeTruthy();
    expect(search.queryByText(/下のキーワード検索も利用できます/)).toBeNull();
  });

  it('keeps proposals editable, runs separately, and exports the last executed plan', async () => {
    const proposedPlan = {
      operation: 'sum',
      measure: 'total',
      groupBy: 'year',
      chart: 'bar',
      filters: [],
    };
    api.post.mockImplementation(async (path: string, body: { plan: object }) => {
      if (path.endsWith('/propose')) return { data: { plan: proposedPlan, clarification: null } };
      if (path.endsWith('/run')) {
        return {
          data: {
            plan: body.plan,
            chart: 'bar',
            columns: ['year', 'value'],
            rows: [[2024, 12]],
            source,
            unit: '人',
          },
        };
      }
      throw new Error(`Unexpected API path: ${path}`);
    });
    renderPage();
    const catalog = await screen.findByRole('tab', { name: 'カタログ' });
    fireEvent.keyDown(catalog, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(screen.getByRole('tab', { name: '分析' }));
    await screen.findByLabelText('対象ファイル');
    enter('対象ファイル', resource.id);
    enter('自然文で集計案を作る（任意）', '年度別の合計を確認したい');
    fireEvent.click(screen.getByRole('button', { name: '集計案を作る' }));
    await screen.findByText(/集計案を入力しました/);
    expect(api.post).toHaveBeenCalledExactlyOnceWith(
      'open-data/analysis/propose',
      { resourceId: resource.id, question: '年度別の合計を確認したい' },
      scope,
    );
    expect((screen.getByLabelText('集計方法') as HTMLSelectElement).value).toBe('sum');
    fireEvent.click(screen.getByRole('button', { name: '絞り込み条件を追加' }));
    const filter = within(screen.getByRole('group', { name: '絞り込み 1' }));
    fireEvent.change(filter.getByLabelText('列'), { target: { value: 'year' } });
    fireEvent.change(filter.getByLabelText('比較方法'), { target: { value: 'gte' } });
    fireEvent.change(filter.getByLabelText('比較する値'), { target: { value: '2024' } });
    fireEvent.click(screen.getByRole('button', { name: '集計を実行' }));
    const table = await screen.findByRole('table', { name: '集計結果' });
    expect(within(table).getByRole('cell', { name: '12' })).toBeTruthy();
    expect(screen.getByText('棒グラフ（単位：人）')).toBeTruthy();
    const request = {
      resourceId: resource.id,
      version: source.version,
      plan: { ...proposedPlan, filters: [{ column: 'year', operator: 'gte', value: '2024' }] },
    };
    expect(api.post).toHaveBeenCalledWith('open-data/analysis/run', request, scope);
    fireEvent.click(screen.getByRole('button', { name: '集計結果をCSVでダウンロード' }));
    await waitFor(() => expect(createUrl).toHaveBeenCalledWith(headerOnlyCsv));
    expect(api.postBlob).toHaveBeenLastCalledWith('open-data/analysis/export', request, scope);
    enter('グラフ', 'none');
    expect(screen.queryByRole('table', { name: '集計結果' })).toBeNull();
  });

  it('discovers XLSX sheets, previews exact cleaning options, and requires fresh confirmation', async () => {
    const previous = {
      sheets: ['概要', '明細'],
      before: [],
      after: [],
      changes: [],
      scores: { before: null, after: null },
    };
    api.post.mockResolvedValueOnce({
      data: {
        ...previous,
        canExport: false,
        issues: [{ code: 'sheet_required', message: 'シートを指定してください。' }],
      },
    });
    api.post.mockResolvedValueOnce({
      data: {
        ...previous,
        canExport: true,
        confirmation: 'opaque-confirmation',
        before: [['件数'], ['12']],
        after: [['利用件数'], ['12']],
        issues: [],
        changes: [{ code: 'rename_columns', message: '列名を変更します。', count: 1 }],
        scores: { before: 1, after: 2 },
      },
    });
    renderPage();
    fireEvent.click(await screen.findByRole('tab', { name: 'データ整形' }));
    await screen.findByLabelText('対象ファイル');
    enter('対象ファイル', workbook.id);
    fireEvent.click(screen.getByRole('button', { name: 'プレビュー', exact: true }));
    await screen.findByText('シートを指定してください。');
    enter('シート', '明細');
    enter('ヘッダー行番号（1から）', '2');
    fireEvent.click(screen.getByLabelText('空行を削除する'));
    fireEvent.click(screen.getByRole('button', { name: '列名変更を追加' }));
    enter('左からの列番号（1から）', '1');
    enter('新しい列名', '利用件数');
    fireEvent.click(screen.getByRole('button', { name: 'プレビュー', exact: true }));
    expect(await screen.findByRole('cell', { name: '利用件数' })).toBeTruthy();
    const request = {
      resourceId: workbook.id,
      options: {
        sheet: '明細',
        headerRow: 2,
        dropBlankRows: true,
        renameColumns: { 1: '利用件数' },
      },
    };
    expect(api.post).toHaveBeenLastCalledWith('open-data/cleaning/preview', request, scope);
    fireEvent.click(screen.getByRole('button', { name: 'プレビューを JSON で保存' }));
    await waitFor(() => expect(createUrl).toHaveBeenCalled());
    const blob = createUrl.mock.calls[0][0];
    const evidence = await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result));
      reader.onerror = reject;
      reader.readAsText(blob);
    });
    expect(JSON.parse(evidence)).toMatchObject({
      ...request,
      scores: { before: 1, after: 2 },
      changes: [{ code: 'rename_columns', count: 1 }],
    });
    expect(JSON.parse(evidence)).not.toHaveProperty('confirmation');
    createUrl.mockClear();
    const button = screen.getByRole<HTMLButtonElement>('button', {
      name: '整形済み CSV をダウンロード',
    });
    expect(button.disabled).toBe(true);
    fireEvent.click(button);
    expect(api.post).toHaveBeenCalledTimes(2);
    expect(api.postBlob).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('整形前と整形後、変更内容を確認しました'));
    fireEvent.click(button);
    await waitFor(() => expect(createUrl).toHaveBeenCalled());
    expect(api.postBlob).toHaveBeenLastCalledWith(
      'open-data/cleaning/export',
      { ...request, confirmation: 'opaque-confirmation' },
      scope,
    );
    enter('ヘッダー行番号（1から）', '3');
    expect(screen.queryByRole('button', { name: '整形済み CSV をダウンロード' })).toBeNull();
  });

  it('records only the discrete trial fields and hides the admin download', async () => {
    api.post.mockResolvedValue({ data: { recorded: true } });
    renderPage();
    fireEvent.click(await screen.findByText('試用結果の記録（任意）'));
    enter('比較区分', 'natural');
    enter('対象機能', 'analysis');
    expect(screen.getByLabelText('比較区分')).toHaveProperty('value', 'pilot');
    enter('対象機能', 'catalog');
    enter('比較区分', 'natural');
    enter('課題コード（英字で始まる半角英数字・ハイフン・下線）', 'Find-01');
    enter('結果', 'success');
    enter('合計所要時間（秒）', '15');
    enter('うち手直し時間（秒）', '2');
    fireEvent.click(screen.getByRole('button', { name: '結果を記録' }));
    await screen.findByText('試用結果を記録しました。');
    expect(api.post).toHaveBeenCalledExactlyOnceWith(
      'open-data/trial/events',
      {
        feature: 'catalog',
        variant: 'natural',
        taskCode: 'Find-01',
        success: true,
        elapsedSeconds: 15,
        reworkSeconds: 2,
      },
      scope,
    );
    expect(screen.queryByRole('button', { name: /管理者/ })).toBeNull();
  });

  it.each([
    [401, 'ログインが必要です。ログインし直してください。'],
    [503, 'オープンデータサービスを利用できません。時間をおいて再度お試しください。'],
  ])('does not expose the workspace if config returns %s', async (status, message) => {
    api.get.mockRejectedValue(new ApiError(status, { detail: 'internal detail' }));
    renderPage(
      <>
        <Availability />
        <OpenDataPage />
      </>,
    );
    expect((await screen.findByRole('alert')).textContent).toBe(message);
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByText('利用不可')).toBeTruthy();
    expect(api.get).toHaveBeenCalledExactlyOnceWith('open-data/config', scope);
  });
});
