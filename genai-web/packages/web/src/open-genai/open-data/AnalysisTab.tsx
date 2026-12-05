import { useRef, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import {
  type AnalysisFilter,
  type AnalysisPlan,
  type AnalysisRequest,
  type AnalysisResult,
  type AnalysisStart,
  type Asset,
  type AssetColumn,
  CHARTS,
  OPERATIONS,
  OPERATORS,
} from './types';
import {
  AssetSelector,
  buttonsStyle,
  DataTable,
  displayCell,
  ErrorMessage,
  Field,
  fieldsStyle,
  inputStyle,
  Loading,
  panelStyle,
  SourceInfo,
  useOpenDataAction,
  valuesOf,
} from './ui';
import { exportAnalysis, proposeAnalysis, runAnalysis } from './useOpenData';

const EMPTY_PLAN: AnalysisPlan = { operation: 'count', filters: [], chart: 'none' };
const MAX_FILTERS = 12;
const numericType = /^(number|integer)$/;
const isMeasure = (column: AssetColumn, operation: AnalysisPlan['operation']) =>
  (operation !== 'sum' && operation !== 'avg') ||
  (numericType.test(column.type) && column.aggregatable !== false);
const columnLabel = (column: AssetColumn) =>
  `${column.label || column.name}${column.unit ? `（${column.unit}）` : ''}`;

type FilterDraft = AnalysisFilter & { id: number };
type PlanDraft = Omit<AnalysisPlan, 'filters'> & { filters: FilterDraft[] };

const toPlan = (draft: PlanDraft, columns: AssetColumn[]): AnalysisPlan | undefined => {
  const { operation, measure, groupBy, chart } = draft;
  if (
    operation !== 'count' &&
    !columns.some((col) => col.name === measure && isMeasure(col, operation))
  )
    return;
  if (groupBy && !columns.some((col) => col.name === groupBy)) return;
  const filters: AnalysisFilter[] = [];
  for (const { column, operator, value } of draft.filters) {
    const col = columns.find((item) => item.name === column);
    if (!col) return;
    if (value === null) {
      if (operator !== 'eq' && operator !== 'ne') return;
      filters.push({ column, operator, value });
    } else if (numericType.test(col.type)) {
      const text = String(value).trim();
      const pattern =
        col.type === 'integer'
          ? /^[+-]?\d+$/
          : /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?$/;
      if (!pattern.test(text)) return;
      // The service accepts exact decimal strings; don't round manually entered integers/decimals.
      filters.push({ column, operator, value: typeof value === 'number' ? value : text });
    } else if (col.type === 'date') {
      if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value)) return;
      filters.push({ column, operator, value });
    } else {
      filters.push({ column, operator, value });
    }
  }
  return {
    operation,
    ...(measure && columns.some((col) => col.name === measure) ? { measure } : {}),
    ...(groupBy ? { groupBy } : {}),
    filters,
    chart: chart ?? 'none',
  };
};

const ResultChart = ({
  result,
  numericMeasure,
}: {
  result: AnalysisResult;
  numericMeasure: boolean;
}) => {
  const type = result.chart ?? result.plan.chart;
  if (type !== 'bar' && type !== 'line') return null;
  const points = result.rows.flatMap((row, index) => {
    const cells = valuesOf(result, row);
    const raw = cells[cells.length - 1];
    const value =
      numericMeasure && typeof raw === 'string' && /^[+-]?\d+(?:\.\d+)?$/.test(raw)
        ? Number(raw)
        : raw;
    return typeof value === 'number' && Number.isFinite(value)
      ? [{ label: cells.length > 1 ? displayCell(cells[0]) : '全体', value, raw, index }]
      : [];
  });
  if (!points.length) return <p>グラフに表示できる数値がありません。</p>;
  const shown = points.slice(0, 30);
  const minimum = Math.min(0, ...shown.map(({ value }) => value));
  const maximum = Math.max(0, ...shown.map(({ value }) => value));
  const magnitude = Math.max(Math.abs(minimum), maximum) || 1;
  const range = maximum / magnitude - minimum / magnitude || 1;
  const x = (index: number) => 48 + ((index + 0.5) * 552) / shown.length;
  const y = (value: number) => 176 - ((value / magnitude - minimum / magnitude) * 150) / range;
  const barWidth = Math.min(44, (552 / shown.length) * 0.65);
  const caption = `${CHARTS[type]}${result.unit ? `（単位：${result.unit}）` : ''}`;
  const labelStep = Math.max(1, Math.ceil(shown.length / 5));

  return (
    <figure className={`${panelStyle} max-w-3xl`}>
      <figcaption className='font-semibold'>{caption}</figcaption>
      <svg viewBox='0 0 640 220' aria-hidden='true' className='w-full text-blue-900'>
        <line x1='48' x2='600' y1={y(0)} y2={y(0)} stroke='currentColor' />
        <text x='42' y={y(0) + 4} textAnchor='end' fontSize='11' fill='currentColor'>
          0
        </text>
        {type === 'line' && (
          <polyline
            points={shown.map(({ value }, i) => `${x(i)},${y(value)}`).join(' ')}
            fill='none'
            stroke='currentColor'
            strokeWidth='2'
          />
        )}
        {shown.map(({ label, value, raw, index }, i) => (
          <g key={index} fill='currentColor'>
            <title>{`${label}：${raw}`}</title>
            {type === 'bar' ? (
              <rect
                x={x(i) - barWidth / 2}
                y={Math.min(y(value), y(0))}
                width={barWidth}
                height={Math.max(1, Math.abs(y(value) - y(0)))}
              />
            ) : (
              <circle cx={x(i)} cy={y(value)} r='3' />
            )}
            {i % labelStep === 0 && (
              <text x={x(i)} y='204' textAnchor='middle' fontSize='11'>
                {label.length > 10 ? `${label.slice(0, 10)}…` : label}
              </text>
            )}
          </g>
        ))}
      </svg>
      <p className='text-sm'>
        {points.length > shown.length ? `先頭 ${shown.length} 件を表示。` : ''}
        {points.length < result.rows.length ? '数値のない行を除いています。' : ''}
        数値は「集計結果」の表で確認できます。
      </p>
    </figure>
  );
};

export const AnalysisTab = ({ assets, start }: { assets: Asset[]; start?: AnalysisStart }) => {
  const { activeTenantId } = useMyTenants();
  const available = assets.filter((asset) => asset.analysisEnabled);
  const [resourceId, setResourceId] = useState(start?.resourceId ?? '');
  const asset = available.find((item) => item.id === resourceId);
  const [question, setQuestion] = useState(start?.question ?? '');
  const [draft, setDraft] = useState<PlanDraft>({ ...EMPTY_PLAN, filters: [] });
  const [proposalMessage, setProposalMessage] = useState('');
  const [result, setResult] = useState<{ data: AnalysisResult; request: AnalysisRequest }>();
  const nextId = useRef(0);
  const action = useOpenDataAction();
  const disabled = Boolean(action.pending);

  const update = (patch: Partial<PlanDraft>) => {
    setDraft((previous) => ({ ...previous, ...patch }));
    setResult(undefined);
    action.setError('');
  };
  const updateFilter = (id: number, patch: Partial<FilterDraft>) =>
    update({
      filters: draft.filters.map((filter) => (filter.id === id ? { ...filter, ...patch } : filter)),
    });

  return (
    <div className='space-y-5'>
      <h2 className='text-xl font-bold'>分析</h2>
      {!available.length ? (
        <p>分析できる承認済みファイルがありません。</p>
      ) : (
        <fieldset disabled={disabled} className='space-y-5'>
          <AssetSelector
            items={available}
            resourceId={asset?.id ?? ''}
            onChange={(id) => {
              setResourceId(id);
              setQuestion('');
              update({ ...EMPTY_PLAN, measure: undefined, groupBy: undefined, filters: [] });
              setProposalMessage('');
            }}
          />
          {resourceId && !asset && (
            <p role='status'>
              選んだ資料を分析できません。利用可能なファイルを選び直してください。
            </p>
          )}
          {asset && (
            <>
              <SourceInfo source={asset} />
              <form
                className={`${panelStyle} space-y-3`}
                onSubmit={(e) => {
                  e.preventDefault();
                  const text = question.trim();
                  if (!text) return;
                  void action.run('集計案を作成しています…', async () => {
                    setProposalMessage('');
                    const proposal = await proposeAnalysis(asset.id, text, activeTenantId);
                    if (proposal.plan) {
                      const plan = proposal.plan;
                      setDraft({
                        ...plan,
                        filters: plan.filters.map((filter) => ({
                          ...filter,
                          id: nextId.current++,
                        })),
                      });
                      setResult(undefined);
                    }
                    const clarification = Array.isArray(proposal.clarification)
                      ? proposal.clarification.join(' ')
                      : proposal.clarification;
                    setProposalMessage(
                      clarification ||
                        (proposal.plan
                          ? '集計案を入力しました。下の条件を確認・修正し、集計を実行してください。'
                          : '集計案を作成できませんでした。質問を変えるか、条件を手動で設定してください。'),
                    );
                  });
                }}
              >
                <Field label='自然文で集計案を作る（任意）'>
                  <textarea
                    className={inputStyle}
                    rows={2}
                    maxLength={500}
                    placeholder='例：年度ごとの件数を棒グラフで見たい'
                    value={question}
                    onChange={(e) => setQuestion(e.target.value)}
                  />
                </Field>
                <Button
                  type='submit'
                  size='sm'
                  variant='outline'
                  disabled={!question.trim()}
                  aria-disabled={!question.trim()}
                >
                  集計案を作る
                </Button>
                <p className='text-sm'>集計案を使わず、下の条件を直接設定することもできます。</p>
                {proposalMessage && <p role='status'>{proposalMessage}</p>}
              </form>

              <form
                className={`${panelStyle} space-y-4`}
                onSubmit={(e) => {
                  e.preventDefault();
                  const plan = toPlan(draft, asset.columns);
                  if (!plan) {
                    action.setError('集計する列と絞り込みの列・値を確認してください。');
                    return;
                  }
                  const request = {
                    resourceId: asset.id,
                    plan,
                    version: asset.version || undefined,
                  };
                  void action.run('集計しています…', async () => {
                    setResult({ data: await runAnalysis(request, activeTenantId), request });
                  });
                }}
              >
                <h3 className='font-bold'>集計条件を確認・編集</h3>
                <div className={fieldsStyle}>
                  <Field label='集計方法'>
                    <select
                      className={inputStyle}
                      value={draft.operation}
                      onChange={(e) => {
                        const operation = e.target.value as AnalysisPlan['operation'];
                        const measure = asset.columns.find(
                          (column) => column.name === draft.measure,
                        );
                        update({
                          operation,
                          measure:
                            measure && isMeasure(measure, operation) ? measure.name : undefined,
                        });
                      }}
                    >
                      {Object.entries(OPERATIONS).map(([id, label]) => (
                        <option key={id} value={id}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label='集計する列'>
                    <select
                      className={inputStyle}
                      required={draft.operation !== 'count'}
                      value={draft.measure ?? ''}
                      onChange={(e) => update({ measure: e.target.value || undefined })}
                    >
                      <option value=''>{draft.operation === 'count' ? '全行' : '列を選択'}</option>
                      {asset.columns
                        .filter((column) => isMeasure(column, draft.operation))
                        .map((column) => (
                          <option key={column.name} value={column.name}>
                            {columnLabel(column)}
                          </option>
                        ))}
                    </select>
                  </Field>
                  <Field label='グループ分けの列'>
                    <select
                      className={inputStyle}
                      value={draft.groupBy ?? ''}
                      onChange={(e) => update({ groupBy: e.target.value || undefined })}
                    >
                      <option value=''>分けない</option>
                      {asset.columns.map((column) => (
                        <option key={column.name} value={column.name}>
                          {columnLabel(column)}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label='グラフ'>
                    <select
                      className={inputStyle}
                      value={draft.chart ?? 'none'}
                      onChange={(e) => update({ chart: e.target.value as AnalysisPlan['chart'] })}
                    >
                      {Object.entries(CHARTS).map(([id, label]) => (
                        <option key={id} value={id}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </Field>
                </div>
                <div className='space-y-3'>
                  {draft.filters.map((filter, index) => {
                    const column = asset.columns.find((item) => item.name === filter.column);
                    const numeric = numericType.test(column?.type ?? '');
                    const isDate = column?.type === 'date';
                    return (
                      <fieldset key={filter.id} className={`${panelStyle} space-y-2`}>
                        <legend className='px-1 font-semibold'>絞り込み {index + 1}</legend>
                        <div className={fieldsStyle}>
                          <Field label='列'>
                            <select
                              className={inputStyle}
                              required
                              value={filter.column}
                              onChange={(e) =>
                                updateFilter(filter.id, { column: e.target.value, value: '' })
                              }
                            >
                              <option value=''>列を選択</option>
                              {asset.columns.map((item) => (
                                <option key={item.name} value={item.name}>
                                  {columnLabel(item)}
                                </option>
                              ))}
                            </select>
                          </Field>
                          <Field label='比較方法'>
                            <select
                              className={inputStyle}
                              value={filter.operator}
                              onChange={(e) =>
                                updateFilter(filter.id, {
                                  operator: e.target.value as AnalysisFilter['operator'],
                                })
                              }
                            >
                              {Object.entries(OPERATORS)
                                .filter(
                                  ([id]) => filter.value !== null || id === 'eq' || id === 'ne',
                                )
                                .map(([id, label]) => (
                                  <option key={id} value={id}>
                                    {label}
                                  </option>
                                ))}
                            </select>
                          </Field>
                          <Field label='比較する値'>
                            <input
                              className={inputStyle}
                              inputMode={numeric ? 'decimal' : 'text'}
                              maxLength={1024}
                              required={(numeric || isDate) && filter.value !== null}
                              disabled={filter.value === null}
                              value={filter.value ?? ''}
                              placeholder={isDate ? 'YYYY-MM-DD' : undefined}
                              onChange={(e) => updateFilter(filter.id, { value: e.target.value })}
                            />
                          </Field>
                        </div>
                        <label className='flex w-fit items-center gap-2'>
                          <input
                            type='checkbox'
                            checked={filter.value === null}
                            onChange={(e) =>
                              updateFilter(filter.id, {
                                value: e.target.checked ? null : '',
                                operator:
                                  e.target.checked && filter.operator !== 'ne'
                                    ? 'eq'
                                    : filter.operator,
                              })
                            }
                          />
                          欠損値と比較する
                        </label>
                        <Button
                          size='sm'
                          variant='text'
                          type='button'
                          onClick={() =>
                            update({ filters: draft.filters.filter(({ id }) => id !== filter.id) })
                          }
                        >
                          絞り込み {index + 1} を削除
                        </Button>
                      </fieldset>
                    );
                  })}
                </div>
                <div className={buttonsStyle}>
                  <Button
                    size='sm'
                    variant='outline'
                    type='button'
                    disabled={draft.filters.length >= MAX_FILTERS}
                    aria-disabled={draft.filters.length >= MAX_FILTERS}
                    onClick={() =>
                      update({
                        filters: [
                          ...draft.filters,
                          { id: nextId.current++, column: '', operator: 'eq', value: '' },
                        ],
                      })
                    }
                  >
                    絞り込み条件を追加
                  </Button>
                  <Button size='sm' variant='solid-fill' type='submit'>
                    集計を実行
                  </Button>
                </div>
              </form>
            </>
          )}
        </fieldset>
      )}
      {action.pending && <Loading>{action.pending}</Loading>}
      <ErrorMessage>{action.error}</ErrorMessage>
      {asset && result && (
        <section className={`${panelStyle} space-y-4`}>
          <h3 className='font-bold'>分析結果</h3>
          <p>
            集計方法：{OPERATIONS[result.data.plan.operation]}
            {result.data.unit ? `・単位：${result.data.unit}` : ''}
          </p>
          {result.data.source && <SourceInfo source={result.data.source} />}
          <ResultChart
            result={result.data}
            numericMeasure={
              result.data.plan.operation === 'count' ||
              asset.columns.some(
                (column) =>
                  column.name === result.data.plan.measure && numericType.test(column.type),
              )
            }
          />
          <DataTable
            caption='集計結果'
            table={{
              ...result.data,
              columns: result.data.columns.map((column, index, columns) => {
                if (typeof column !== 'string') return column;
                const definition = asset.columns.find(({ name }) => name === column);
                return {
                  name: column,
                  label:
                    index === columns.length - 1
                      ? OPERATIONS[result.data.plan.operation]
                      : definition?.label || column,
                };
              }),
            }}
          />
          <Button
            size='sm'
            variant='outline'
            type='button'
            disabled={disabled}
            aria-disabled={disabled}
            onClick={() =>
              void action.run('CSVを取得しています…', () =>
                exportAnalysis(result.request, activeTenantId),
              )
            }
          >
            集計結果をCSVでダウンロード
          </Button>
        </section>
      )}
    </div>
  );
};
