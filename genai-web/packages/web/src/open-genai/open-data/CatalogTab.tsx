import { useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import type { DatasetQuery } from './types';
import {
  buttonsStyle,
  ErrorMessage,
  ExternalLink,
  Field,
  fieldsStyle,
  inputStyle,
  Loading,
  panelStyle,
  RequestError,
  SourceInfo,
  useOpenDataAction,
} from './ui';
import { downloadResource, useOpenDataDataset, useOpenDataDatasets } from './useOpenData';

const PAGE_SIZE = 20;
const INITIAL_QUERY: DatasetQuery = { q: '', category: '', format: '', year: '', normalized: true };

const DatasetDetail = ({ id }: { id: string }) => {
  const { activeTenantId } = useMyTenants();
  const [offset, setOffset] = useState(0);
  const detail = useOpenDataDataset(id, offset, PAGE_SIZE);
  const action = useOpenDataAction();
  if (detail.error) return <RequestError error={detail.error} retry={() => void detail.mutate()} />;
  if (!detail.data) return <Loading />;
  const dataset = detail.data;
  return (
    <article className={`${panelStyle} space-y-4`}>
      <h3 className='text-lg font-bold'>資料の詳細：{dataset.title}</h3>
      {dataset.description && <p className='whitespace-pre-line'>{dataset.description}</p>}
      <SourceInfo source={dataset} />
      <h4 className='font-semibold'>公開ファイル・リンク</h4>
      {dataset.resources.length === 0 && <p>利用できるファイルやリンクがありません。</p>}
      <ul className='space-y-3'>
        {dataset.resources.map((resource) => (
          <li key={resource.id} className='space-y-2 border-t border-solid-gray-300 pt-3'>
            <p className='font-semibold'>
              {resource.title}（{resource.format}）
            </p>
            <div className={buttonsStyle}>
              <ExternalLink href={resource.sourceUrl}>元の公開先（新しいタブ）</ExternalLink>
              {resource.hasFile ? (
                <Button
                  type='button'
                  size='sm'
                  variant='outline'
                  disabled={Boolean(action.pending)}
                  aria-disabled={Boolean(action.pending)}
                  aria-label={`${resource.title}：承認済みファイルをダウンロード`}
                  onClick={() =>
                    void action.run(resource.id, async () => {
                      await downloadResource(resource, activeTenantId);
                    })
                  }
                >
                  {action.pending === resource.id ? '取得中…' : '承認済みファイルをダウンロード'}
                </Button>
              ) : (
                <span className='text-sm text-solid-gray-700'>承認済みファイルなし</span>
              )}
            </div>
          </li>
        ))}
      </ul>
      {(offset > 0 || dataset.resourceCount > dataset.resourceLimit) && (
        <nav aria-label='ファイル一覧のページ切り替え' className={buttonsStyle}>
          <Button
            type='button'
            size='sm'
            variant='outline'
            disabled={offset === 0}
            aria-disabled={offset === 0}
            onClick={() => setOffset(Math.max(0, dataset.resourceOffset - dataset.resourceLimit))}
          >
            前のファイル一覧
          </Button>
          <Button
            type='button'
            size='sm'
            variant='outline'
            disabled={dataset.resourceOffset + dataset.resourceLimit >= dataset.resourceCount}
            aria-disabled={dataset.resourceOffset + dataset.resourceLimit >= dataset.resourceCount}
            onClick={() => setOffset(dataset.resourceOffset + dataset.resourceLimit)}
          >
            次のファイル一覧
          </Button>
          <span>
            {dataset.resources.length > 0 &&
              `${dataset.resourceOffset + 1}〜${dataset.resourceOffset + dataset.resources.length} / `}
            {dataset.resourceCount} 件
          </span>
        </nav>
      )}
      <ErrorMessage>{action.error}</ErrorMessage>
    </article>
  );
};

export const CatalogTab = () => {
  const [draft, setDraft] = useState(INITIAL_QUERY);
  const [query, setQuery] = useState(INITIAL_QUERY);
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState('');
  const catalog = useOpenDataDatasets(query, offset, PAGE_SIZE);

  const changePage = (next: number) => {
    setSelected('');
    setOffset(next);
  };
  const search = (value: DatasetQuery) => {
    const next = {
      q: value.q.trim(),
      category: value.category.trim(),
      format: value.format.trim(),
      year: value.year.trim(),
      normalized: value.normalized,
    };
    if (
      offset === 0 &&
      (Object.keys(next) as (keyof DatasetQuery)[]).every((key) => next[key] === query[key])
    ) {
      void catalog.mutate();
    }
    setQuery(next);
    changePage(0);
  };

  const setField = (field: keyof Omit<DatasetQuery, 'normalized'>, value: string) =>
    setDraft((previous) => ({ ...previous, [field]: value }));

  return (
    <div className='space-y-5'>
      <h2 className='text-xl font-bold'>カタログ検索</h2>
      <form
        className={`${panelStyle} space-y-4`}
        onSubmit={(e) => {
          e.preventDefault();
          search(draft);
        }}
      >
        <div className={fieldsStyle}>
          <Field label='キーワード'>
            <input
              className={inputStyle}
              type='search'
              maxLength={250}
              value={draft.q}
              onChange={(e) => setField('q', e.target.value)}
            />
          </Field>
          <Field label='分野'>
            <input
              className={inputStyle}
              maxLength={120}
              value={draft.category}
              onChange={(e) => setField('category', e.target.value)}
            />
          </Field>
          <Field label='ファイル形式'>
            <input
              className={inputStyle}
              maxLength={32}
              placeholder='例：CSV'
              value={draft.format}
              onChange={(e) => setField('format', e.target.value)}
            />
          </Field>
          <Field label='年（西暦）'>
            <input
              className={inputStyle}
              maxLength={16}
              placeholder='例：2024'
              value={draft.year}
              onChange={(e) => setField('year', e.target.value)}
            />
          </Field>
        </div>
        <label className='flex w-fit items-center gap-2'>
          <input
            type='checkbox'
            checked={draft.normalized}
            onChange={(e) => setDraft({ ...draft, normalized: e.target.checked })}
          />
          表記ゆれを吸収して検索（全角・半角など）
        </label>
        <div className={buttonsStyle}>
          <Button size='sm' variant='solid-fill' type='submit'>
            検索
          </Button>
          <Button
            size='sm'
            variant='outline'
            type='button'
            onClick={() => {
              setDraft(INITIAL_QUERY);
              search(INITIAL_QUERY);
            }}
          >
            条件をクリア
          </Button>
        </div>
      </form>

      {catalog.error ? (
        <RequestError error={catalog.error} retry={() => void catalog.mutate()} />
      ) : catalog.data ? (
        <>
          <p role='status'>
            {catalog.data.total.toLocaleString('ja-JP')} 件
            {catalog.data.items.length > 0 &&
              `（${catalog.data.offset + 1}〜${catalog.data.offset + catalog.data.items.length} 件目）`}
            {catalog.data.version && `・カタログ版：${catalog.data.version}`}
          </p>
          {catalog.data.items.length === 0 ? (
            <p>条件に一致する資料がありません。</p>
          ) : (
            <ul className='divide-y divide-solid-gray-300 rounded-8 border border-solid-gray-300'>
              {catalog.data.items.map((dataset) => (
                <li
                  key={dataset.id}
                  className='flex flex-wrap items-center justify-between gap-3 p-3'
                >
                  <div className='min-w-0'>
                    <p className='break-words font-semibold'>{dataset.title}</p>
                    <p className='text-sm text-solid-gray-700'>
                      {[dataset.category, dataset.year].filter(Boolean).join('・')}
                    </p>
                  </div>
                  <Button
                    size='sm'
                    type='button'
                    variant='outline'
                    aria-label={`${dataset.title}の詳細`}
                    aria-expanded={selected === dataset.id}
                    onClick={() => setSelected(selected === dataset.id ? '' : dataset.id)}
                  >
                    {selected === dataset.id ? '詳細を閉じる' : '詳細を見る'}
                  </Button>
                  {selected === dataset.id && (
                    <div className='w-full'>
                      <DatasetDetail key={dataset.id} id={dataset.id} />
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          {(catalog.data.offset > 0 || catalog.data.total > catalog.data.limit) && (
            <nav aria-label='カタログのページ切り替え' className={buttonsStyle}>
              <Button
                size='sm'
                variant='outline'
                type='button'
                disabled={catalog.data.offset === 0}
                aria-disabled={catalog.data.offset === 0}
                onClick={() => changePage(Math.max(0, offset - (catalog.data?.limit ?? PAGE_SIZE)))}
              >
                前のページ
              </Button>
              <Button
                size='sm'
                variant='outline'
                type='button'
                disabled={catalog.data.offset + catalog.data.limit >= catalog.data.total}
                aria-disabled={catalog.data.offset + catalog.data.limit >= catalog.data.total}
                onClick={() => changePage(offset + (catalog.data?.limit ?? PAGE_SIZE))}
              >
                次のページ
              </Button>
            </nav>
          )}
        </>
      ) : (
        <Loading />
      )}
    </div>
  );
};
