import { useRef, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import type { Asset, Cell, CleaningOptions, CleaningPreview, CleaningRequest } from './types';
import {
  AssetSelector,
  buttonsStyle,
  DataTable,
  displayCell,
  ErrorMessage,
  ExternalLink,
  Field,
  fieldsStyle,
  inputStyle,
  Loading,
  panelStyle,
  SourceInfo,
  useOpenDataAction,
} from './ui';
import { exportCleaning, previewCleaning, saveOpenDataBlob } from './useOpenData';

type Rename = { id: number; column: string; label: string };
const MAX_COLUMNS = 256;

const PreviewRows = ({ label, rows, total }: { label: string; rows: Cell[][]; total?: number }) => (
  <DataTable
    table={{
      columns: Array.from(
        { length: Math.max(0, ...rows.map((row) => row.length)) },
        (_, index) => `列 ${index + 1}`,
      ),
      rows,
    }}
    caption={`${label}${total === undefined ? '' : `（全 ${total.toLocaleString('ja-JP')} 行）`}`}
  />
);

const scoreLabels: Record<string, string> = {
  score: 'スコア',
  max_score: '満点',
  passed: '適合',
  failed: '不適合',
  total: '合計',
  level: 'レベル',
  findings: '検出事項',
};

const Score = ({ label, value }: { label: string; value: CleaningPreview['scores']['before'] }) => (
  <div>
    <h5 className='font-semibold'>{label}</h5>
    {value === null ? (
      <p>スコアなし</p>
    ) : typeof value === 'number' ? (
      <p>{value}</p>
    ) : (
      <>
        <p>検出した表：{value.tables} 件</p>
        <ul className='list-disc space-y-1 pl-5 text-sm'>
          {Object.entries(value.levels).map(([level, detail]) => {
            const metrics = Object.entries(detail).filter(
              ([key, item]) =>
                key !== 'level' &&
                item !== null &&
                (typeof item === 'number' || typeof item === 'boolean' || typeof item === 'string'),
            );
            return (
              <li key={level}>
                レベル {level}
                {metrics.length > 0 &&
                  `：${metrics.map(([key, item]) => `${scoreLabels[key] ?? key} ${displayCell(item)}`).join('、')}`}
              </li>
            );
          })}
        </ul>
      </>
    )}
  </div>
);

export const CleaningTab = ({ assets }: { assets: Asset[] }) => {
  const { activeTenantId } = useMyTenants();
  const available = assets.filter((asset) => /^(csv|xlsx)$/i.test(asset.format));
  const [resourceId, setResourceId] = useState('');
  const asset = available.find((item) => item.id === resourceId);
  const isWorkbook = asset?.format.toLowerCase() === 'xlsx';
  const [sheet, setSheet] = useState('');
  const [sheets, setSheets] = useState<string[]>([]);
  const [header, setHeader] = useState('1');
  const [dropBlank, setDropBlank] = useState(false);
  const [encoding, setEncoding] = useState<CleaningOptions['encoding']>();
  const [renames, setRenames] = useState<Rename[]>([]);
  const nextId = useRef(0);
  const [preview, setPreview] = useState<{ data: CleaningPreview; request: CleaningRequest }>();
  const [confirmed, setConfirmed] = useState(false);
  const action = useOpenDataAction();
  const disabled = Boolean(action.pending);

  const invalidatePreview = () => {
    setPreview(undefined);
    setConfirmed(false);
    action.setError('');
  };
  const changeRename = (id: number, patch: Partial<Rename>) => {
    setRenames((previous) =>
      previous.map((item) => (item.id === id ? { ...item, ...patch } : item)),
    );
    invalidatePreview();
  };

  const requestPreview = () => {
    if (!asset) return;
    invalidatePreview();
    const headerRow = Number(header);
    const renameColumns = Object.fromEntries(
      renames.map(({ column, label }) => [String(Number(column)), label.trim()]),
    );
    if (
      !Number.isInteger(headerRow) ||
      headerRow < 1 ||
      headerRow > 10_000 ||
      Object.keys(renameColumns).length !== renames.length ||
      renames.some(({ column, label }) => {
        const index = Number(column);
        return !Number.isInteger(index) || index < 1 || index > MAX_COLUMNS || !label.trim();
      })
    ) {
      action.setError('ヘッダー行と新しい列名を確認してください。同じ列は一度だけ指定できます。');
      return;
    }
    const request = {
      resourceId: asset.id,
      options: {
        headerRow,
        dropBlankRows: dropBlank,
        renameColumns,
        ...(isWorkbook && sheet ? { sheet } : {}),
        ...(!isWorkbook && encoding ? { encoding } : {}),
      },
    };
    void action.run('整形結果を確認しています…', async () => {
      const data = await previewCleaning(request, activeTenantId);
      setSheets(data.sheets);
      setPreview({ data, request });
    });
  };

  return (
    <div className='space-y-5'>
      <h2 className='text-xl font-bold'>データ整形</h2>
      {!available.length ? (
        <p>整形できる承認済みの CSV・XLSX ファイルがありません。</p>
      ) : (
        <form
          className={`${panelStyle} space-y-4`}
          onSubmit={(e) => {
            e.preventDefault();
            requestPreview();
          }}
        >
          <fieldset disabled={disabled} className='space-y-4'>
            <AssetSelector
              items={available}
              resourceId={asset?.id ?? ''}
              onChange={(id) => {
                setResourceId(id);
                setSheet('');
                setSheets([]);
                setHeader('1');
                setDropBlank(false);
                setEncoding(undefined);
                setRenames([]);
                invalidatePreview();
              }}
            />
            {asset && (
              <>
                <SourceInfo source={asset} />
                <div className={fieldsStyle}>
                  {isWorkbook ? (
                    <Field label='シート'>
                      <select
                        className={inputStyle}
                        value={sheet}
                        onChange={(e) => {
                          setSheet(e.target.value);
                          invalidatePreview();
                        }}
                      >
                        <option value=''>
                          {sheets.length === 0 ? 'プレビューで候補を表示' : '未指定（1枚なら自動）'}
                        </option>
                        {sheets.map((name) => (
                          <option key={name}>{name}</option>
                        ))}
                      </select>
                    </Field>
                  ) : (
                    <Field label='入力ファイルの文字コード'>
                      <select
                        className={inputStyle}
                        value={encoding ?? ''}
                        onChange={(e) => {
                          setEncoding((e.target.value || undefined) as CleaningOptions['encoding']);
                          invalidatePreview();
                        }}
                      >
                        <option value=''>自動判定</option>
                        <option value='utf-8'>UTF-8</option>
                        <option value='cp932'>CP932（Windows の Shift_JIS）</option>
                      </select>
                    </Field>
                  )}
                  <Field label='ヘッダー行番号（1から）'>
                    <input
                      className={inputStyle}
                      type='number'
                      min={1}
                      max={10_000}
                      required
                      value={header}
                      onChange={(e) => {
                        setHeader(e.target.value);
                        invalidatePreview();
                      }}
                    />
                  </Field>
                </div>
                {isWorkbook && !sheets.length && (
                  <p className='text-sm'>XLSXのシート候補は「プレビュー」で取得できます。</p>
                )}
                <p className='text-sm'>ヘッダーより前の行は CSV 出力の対象外です。</p>
                <label className='flex w-fit items-center gap-2'>
                  <input
                    type='checkbox'
                    checked={dropBlank}
                    onChange={(e) => {
                      setDropBlank(e.target.checked);
                      invalidatePreview();
                    }}
                  />
                  空行を削除する
                </label>
                <div className='space-y-3'>
                  {renames.map((rename, index) => (
                    <fieldset key={rename.id} className={`${panelStyle} space-y-2`}>
                      <legend className='px-1 font-semibold'>列名変更 {index + 1}</legend>
                      <div className={fieldsStyle}>
                        <Field label='左からの列番号（1から）'>
                          <input
                            className={inputStyle}
                            type='number'
                            min={1}
                            max={MAX_COLUMNS}
                            required
                            value={rename.column}
                            onChange={(e) => changeRename(rename.id, { column: e.target.value })}
                          />
                        </Field>
                        <Field label='新しい列名'>
                          <input
                            className={inputStyle}
                            maxLength={32767}
                            required
                            value={rename.label}
                            onChange={(e) => changeRename(rename.id, { label: e.target.value })}
                          />
                        </Field>
                      </div>
                      <Button
                        size='sm'
                        variant='text'
                        type='button'
                        onClick={() => {
                          setRenames(renames.filter(({ id }) => id !== rename.id));
                          invalidatePreview();
                        }}
                      >
                        列名変更 {index + 1} を削除
                      </Button>
                    </fieldset>
                  ))}
                </div>
                <div className={buttonsStyle}>
                  <Button
                    size='sm'
                    variant='outline'
                    type='button'
                    aria-disabled={renames.length >= MAX_COLUMNS}
                    disabled={renames.length >= MAX_COLUMNS}
                    onClick={() => {
                      setRenames([...renames, { id: nextId.current++, column: '', label: '' }]);
                      invalidatePreview();
                    }}
                  >
                    列名変更を追加
                  </Button>
                  <Button size='sm' variant='solid-fill' type='submit'>
                    プレビュー
                  </Button>
                </div>
              </>
            )}
          </fieldset>
        </form>
      )}
      {action.pending && <Loading>{action.pending}</Loading>}
      <ErrorMessage>{action.error}</ErrorMessage>
      {asset && preview && (
        <section className={`${panelStyle} space-y-4`}>
          <h3 className='font-bold'>整形プレビュー</h3>
          {preview.data.source && <SourceInfo source={preview.data.source} />}
          <div className='grid min-w-0 gap-4 lg:grid-cols-2'>
            <PreviewRows
              label='整形前'
              rows={preview.data.before}
              total={preview.data.beforeRowCount}
            />
            <PreviewRows
              label='整形後'
              rows={preview.data.after}
              total={preview.data.afterRowCount}
            />
          </div>
          {preview.data.previewTruncated && <p>プレビューではファイルの一部を表示しています。</p>}
          <div>
            <h4 className='font-semibold'>検出した問題・注意点</h4>
            {preview.data.issues.length ? (
              <ul className='list-disc space-y-1 pl-5'>
                {preview.data.issues.map((issue, index) => (
                  <li key={`${issue.code}-${issue.location}-${index}`}>
                    {issue.blocking === true ? '出力不可：' : ''}
                    {issue.message}
                    {issue.location && `（${issue.location}）`}
                  </li>
                ))}
              </ul>
            ) : (
              <p>検出された問題はありません。</p>
            )}
            {Boolean(preview.data.omittedIssueCount) && (
              <p>他にも {preview.data.omittedIssueCount} 件あります。</p>
            )}
          </div>
          <div>
            <h4 className='font-semibold'>変更内容</h4>
            {preview.data.changes.length ? (
              <ul className='list-disc space-y-1 pl-5'>
                {preview.data.changes.map((change) => (
                  <li key={change.code}>
                    {change.message}（{change.count.toLocaleString('ja-JP')} 件）
                  </li>
                ))}
              </ul>
            ) : (
              <p>変更はありません。</p>
            )}
          </div>
          <div className='space-y-2'>
            <h4 className='font-semibold'>
              品質スコア
              {preview.data.scores.engine &&
                `（${preview.data.scores.engine} ${preview.data.scores.version ?? ''}）`}
            </h4>
            <div className='grid gap-3 sm:grid-cols-2'>
              <Score label='整形前のスコア' value={preview.data.scores.before} />
              <Score label='整形後のスコア' value={preview.data.scores.after} />
            </div>
          </div>
          {preview.data.ods && (
            <div className='space-y-2'>
              <h4 className='font-semibold'>
                項目定義チェック：{preview.data.ods.name}（{preview.data.ods.version}）
              </h4>
              <ExternalLink href={preview.data.ods.sourceUrl}>
                定義の出典（新しいタブ）
              </ExternalLink>
              <p>
                {preview.data.ods.status === 'not-evaluated'
                  ? '整形結果がないため判定していません。'
                  : preview.data.ods.issueCount
                    ? `適合を確認する項目が ${preview.data.ods.issueCount} 件あります。`
                    : 'この試用で設定した項目定義に適合しています。'}
              </p>
              <ul className='list-disc space-y-1 pl-5'>
                {preview.data.ods.issues.map((issue) => (
                  <li key={`${issue.code}-${issue.location}-${issue.message}`}>
                    {issue.message}（{issue.location}）
                  </li>
                ))}
              </ul>
            </div>
          )}
          <Button
            type='button'
            size='sm'
            variant='outline'
            disabled={disabled}
            aria-disabled={disabled}
            onClick={() =>
              void action.run('プレビューを保存しています…', async () => {
                const { confirmation: _confirmation, ...evidence } = preview.data;
                saveOpenDataBlob(
                  new Blob([JSON.stringify({ ...preview.request, ...evidence }, null, 2)], {
                    type: 'application/json;charset=utf-8',
                  }),
                  'open-data-cleaning-preview.json',
                );
              })
            }
          >
            プレビューを JSON で保存
          </Button>
          {preview.data.canExport && preview.data.confirmation ? (
            <fieldset disabled={disabled} className='space-y-3 border-t border-solid-gray-300 pt-3'>
              <label className='flex w-fit items-center gap-2'>
                <input
                  type='checkbox'
                  checked={confirmed}
                  onChange={(e) => {
                    setConfirmed(e.target.checked);
                    action.setError('');
                  }}
                />
                整形前と整形後、変更内容を確認しました
              </label>
              <Button
                type='button'
                size='sm'
                variant='solid-fill'
                disabled={!confirmed}
                aria-disabled={!confirmed}
                onClick={() => {
                  const token = preview.data.confirmation;
                  if (!confirmed || !token) return;
                  setConfirmed(false);
                  void action.run('CSVを取得しています…', () =>
                    exportCleaning(preview.request, token, activeTenantId),
                  );
                }}
              >
                整形済み CSV をダウンロード
              </Button>
            </fieldset>
          ) : (
            <p>このプレビューからは CSV を出力できません。問題や整形条件を確認してください。</p>
          )}
        </section>
      )}
    </div>
  );
};
