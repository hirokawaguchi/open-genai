import { type ReactNode, useRef, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import type { Asset, ResultTable, Source, TableColumn } from './types';
import { openDataError } from './useOpenData';

export const inputStyle =
  'w-full min-w-0 rounded-6 border border-solid-gray-600 bg-white px-2.5 py-2 text-solid-gray-900 outline-offset-2 focus-visible:outline-2 focus-visible:outline-blue-900 disabled:bg-solid-gray-100';
export const panelStyle = 'min-w-0 rounded-8 border border-solid-gray-300 p-4';
export const fieldsStyle = 'grid min-w-0 gap-4 sm:grid-cols-2 lg:grid-cols-3';
export const buttonsStyle = 'flex flex-wrap items-center gap-3';
export const linkStyle =
  'break-words text-blue-900 underline underline-offset-2 focus-visible:outline-2';

export const ErrorMessage = ({ children }: { children: ReactNode }) =>
  children ? (
    <p role='alert' className='text-error-1'>
      {children}
    </p>
  ) : null;

export const Loading = ({ children = '読み込み中…' }: { children?: ReactNode }) => (
  <p role='status' className='text-solid-gray-700'>
    {children}
  </p>
);

export const RequestError = ({ error, retry }: { error: unknown; retry: () => void }) => (
  <div className='flex flex-col items-start gap-2'>
    <ErrorMessage>{openDataError(error)}</ErrorMessage>
    <Button size='sm' variant='outline' type='button' onClick={retry}>
      再読み込み
    </Button>
  </div>
);

export const Field = ({ label, children }: { label: string; children: ReactNode }) => (
  <label className='flex min-w-0 flex-col gap-1'>
    <span className='font-semibold'>{label}</span>
    {children}
  </label>
);

export const AssetSelector = ({
  items,
  resourceId,
  onChange,
}: {
  items: Asset[];
  resourceId: string;
  onChange: (id: string) => void;
}) => (
  <Field label='対象ファイル'>
    <select className={inputStyle} value={resourceId} onChange={(e) => onChange(e.target.value)}>
      <option value=''>ファイルを選択</option>
      {items.map((item) => (
        <option key={item.id} value={item.id}>
          {item.title}（{item.format}）
        </option>
      ))}
    </select>
  </Field>
);

export const ExternalLink = ({ href, children }: { href?: string | null; children: ReactNode }) => {
  if (!href) return null;
  try {
    const url = new URL(href);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    return (
      <a className={linkStyle} href={url.href} target='_blank' rel='noreferrer'>
        {children}
      </a>
    );
  } catch {
    return null;
  }
};

export const SourceInfo = ({ source }: { source: Source }) => {
  const entries = [
    ['資料名', source.title],
    ['版', source.version],
    ['更新日', source.updatedAt],
    ['取得日', source.acquiredAt],
    ['ライセンス', source.license],
  ].filter((entry) => entry[1]);
  return (
    <div className='space-y-2'>
      <dl className='flex flex-wrap gap-x-4 gap-y-1 text-sm'>
        {entries.map(([label, value]) => (
          <div className='flex flex-wrap gap-x-1' key={label}>
            <dt className='font-semibold'>{label}：</dt>
            <dd className='break-words'>{value}</dd>
          </div>
        ))}
      </dl>
      <ExternalLink href={source.sourceUrl}>出典ページを開く（新しいタブ）</ExternalLink>
    </div>
  );
};

export const columnId = (column: TableColumn, index: number) =>
  typeof column === 'string' ? column : (column.key ?? column.name ?? column.id ?? String(index));

export const columnTitle = (column: TableColumn, index: number) =>
  typeof column === 'string' ? column : (column.label ?? column.title ?? columnId(column, index));

export const valuesOf = (table: ResultTable, row: ResultTable['rows'][number]) =>
  Array.isArray(row) ? row : table.columns.map((column, index) => row[columnId(column, index)]);

export const displayCell = (value: unknown): string => {
  if (value === undefined || value === null || value === '') return '—';
  if (typeof value === 'boolean') return value ? 'はい' : 'いいえ';
  return typeof value === 'object' ? JSON.stringify(value) : String(value);
};

export const DataTable = ({ table, caption }: { table: ResultTable; caption: string }) => {
  if (!table.columns.length || !table.rows.length) return <p>{caption}：データがありません。</p>;
  return (
    <div className='overflow-x-auto'>
      <table className='w-full border-collapse text-left text-sm'>
        <caption className='mb-2 text-left font-semibold'>{caption}</caption>
        <thead className='bg-solid-gray-100'>
          <tr>
            {table.columns.map((column, index) => (
              <th
                scope='col'
                key={`${columnId(column, index)}-${index}`}
                className='border border-solid-gray-300 px-3 py-2'
              >
                {columnTitle(column, index)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {table.rows.map((row, i) => {
            const cells = valuesOf(table, row);
            return (
              // Read-only API result rows have no identifiers and never reorder in place.
              <tr key={i}>
                {table.columns.map((column, index) => (
                  <td
                    key={`${columnId(column, index)}-${index}`}
                    className='border border-solid-gray-300 px-3 py-2'
                  >
                    {displayCell(cells[index])}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
};

export const useOpenDataAction = () => {
  const [pending, setPending] = useState('');
  const [error, setError] = useState('');
  const active = useRef(false);
  const run = async (label: string, handler: () => Promise<void>) => {
    if (active.current) return;
    active.current = true;
    setPending(label);
    setError('');
    try {
      await handler();
    } catch (e) {
      setError(openDataError(e));
    } finally {
      active.current = false;
      setPending('');
    }
  };
  return { pending, error, setError, run };
};
