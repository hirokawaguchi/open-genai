import { useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import type { TrialEvent } from './types';
import {
  buttonsStyle,
  ErrorMessage,
  Field,
  fieldsStyle,
  inputStyle,
  Loading,
  panelStyle,
  useOpenDataAction,
} from './ui';
import { downloadTrialEvidence, downloadTrialMetrics, recordTrial } from './useOpenData';

const FEATURES: Record<TrialEvent['feature'], string> = {
  catalog: 'カタログ',
  analysis: '分析',
  cleaning: 'データ整形',
};
const VARIANTS: Record<TrialEvent['variant'], string> = {
  current: '従来の手順',
  pilot: '試用版',
  raw: '表記ゆれを吸収しないカタログ検索',
  api: 'カタログ API',
  natural: '自然文カタログ検索',
};
const MAX_SECONDS = 14_400;

export const TrialSection = ({ canExportMetrics }: { canExportMetrics: boolean }) => {
  const { activeTenantId } = useMyTenants();
  const [feature, setFeature] = useState<TrialEvent['feature']>('catalog');
  const [variant, setVariant] = useState<TrialEvent['variant']>('pilot');
  const [taskCode, setTaskCode] = useState('');
  const [result, setResult] = useState('');
  const [elapsed, setElapsed] = useState('');
  const [rework, setRework] = useState('0');
  const [recorded, setRecorded] = useState(false);
  const action = useOpenDataAction();
  const disabled = Boolean(action.pending);

  return (
    <details className={panelStyle}>
      <summary className='cursor-pointer font-semibold'>試用結果の記録（任意）</summary>
      <div className='mt-3 space-y-3'>
        <p>配布された課題コードを使ってください。名前や質問、資料の内容は入力しません。</p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setRecorded(false);
            const elapsedSeconds = Number(elapsed);
            const reworkSeconds = Number(rework);
            if (
              !/^[A-Za-z][A-Za-z0-9_-]{0,23}$/.test(taskCode) ||
              !elapsed ||
              !rework ||
              !result ||
              !Number.isFinite(elapsedSeconds) ||
              !Number.isFinite(reworkSeconds) ||
              elapsedSeconds < 0 ||
              elapsedSeconds > MAX_SECONDS ||
              reworkSeconds < 0 ||
              reworkSeconds > elapsedSeconds
            ) {
              action.setError(
                '課題コードと結果を確認してください。手直し時間は合計所要時間以下です。',
              );
              return;
            }
            void action.run('試用結果を記録しています…', async () => {
              await recordTrial(
                {
                  feature,
                  variant,
                  taskCode,
                  success: result === 'success',
                  elapsedSeconds,
                  reworkSeconds,
                },
                activeTenantId,
              );
              setTaskCode('');
              setResult('');
              setElapsed('');
              setRework('0');
              setRecorded(true);
            });
          }}
        >
          <fieldset disabled={disabled} className='space-y-3'>
            <div className={fieldsStyle}>
              <Field label='対象機能'>
                <select
                  className={inputStyle}
                  value={feature}
                  onChange={(e) => {
                    const next = e.target.value as TrialEvent['feature'];
                    setFeature(next);
                    if (next !== 'catalog' && variant !== 'current' && variant !== 'pilot') {
                      setVariant('pilot');
                    }
                  }}
                >
                  {Object.entries(FEATURES).map(([id, label]) => (
                    <option key={id} value={id}>
                      {label}
                    </option>
                  ))}
                </select>
              </Field>
              <Field label='比較区分'>
                <select
                  className={inputStyle}
                  value={variant}
                  onChange={(e) => setVariant(e.target.value as TrialEvent['variant'])}
                >
                  {Object.entries(VARIANTS)
                    .filter(([id]) => feature === 'catalog' || id === 'current' || id === 'pilot')
                    .map(([id, label]) => (
                      <option key={id} value={id}>
                        {label}
                      </option>
                    ))}
                </select>
              </Field>
              <Field label='課題コード（英字で始まる半角英数字・ハイフン・下線）'>
                <input
                  className={inputStyle}
                  value={taskCode}
                  onChange={(e) => setTaskCode(e.target.value)}
                  required
                  pattern={'[A-Za-z][A-Za-z0-9_\\-]{0,23}'}
                  maxLength={24}
                  autoComplete='off'
                  placeholder='例：Find-01'
                />
              </Field>
              <Field label='結果'>
                <select
                  className={inputStyle}
                  value={result}
                  required
                  onChange={(e) => setResult(e.target.value)}
                >
                  <option value=''>結果を選択</option>
                  <option value='success'>達成</option>
                  <option value='failure'>未達成</option>
                </select>
              </Field>
              <Field label='合計所要時間（秒）'>
                <input
                  className={inputStyle}
                  type='number'
                  step='any'
                  min={0}
                  max={MAX_SECONDS}
                  required
                  value={elapsed}
                  onChange={(e) => setElapsed(e.target.value)}
                />
              </Field>
              <Field label='うち手直し時間（秒）'>
                <input
                  className={inputStyle}
                  type='number'
                  step='any'
                  min={0}
                  max={MAX_SECONDS}
                  required
                  value={rework}
                  onChange={(e) => setRework(e.target.value)}
                />
              </Field>
            </div>
            <div className={buttonsStyle}>
              <Button size='sm' type='submit' variant='solid-fill'>
                結果を記録
              </Button>
              {canExportMetrics && (
                <>
                  <Button
                    size='sm'
                    type='button'
                    variant='outline'
                    onClick={() =>
                      void action.run('試用結果を取得しています…', () =>
                        downloadTrialMetrics(activeTenantId),
                      )
                    }
                  >
                    試用結果をCSVでダウンロード（管理者）
                  </Button>
                  <Button
                    size='sm'
                    type='button'
                    variant='outline'
                    onClick={() =>
                      void action.run('試用記録を取得しています…', () =>
                        downloadTrialEvidence(activeTenantId),
                      )
                    }
                  >
                    整形履歴を含む試用記録をZIPで取得（管理者）
                  </Button>
                </>
              )}
            </div>
          </fieldset>
        </form>
        {recorded && <p role='status'>試用結果を記録しました。</p>}
        {action.pending && <Loading>{action.pending}</Loading>}
        <ErrorMessage>{action.error}</ErrorMessage>
      </div>
    </details>
  );
};
