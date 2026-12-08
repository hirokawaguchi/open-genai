import { type KeyboardEvent, useId, useState } from 'react';
import { PageTitle } from '@/components/PageTitle';
import { ManagedAppHeader } from '@/features/exapp/components/ManagedAppHeader';
import { useRegisteredAppMeta } from '@/features/exapp/hooks/useRegisteredAppMeta';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { LayoutBody } from '@/layout/LayoutBody';
import { useMyTenants } from '@/open-genai/tenants/useTenants';
import { AnalysisTab } from './AnalysisTab';
import { CatalogTab } from './CatalogTab';
import { CleaningTab } from './CleaningTab';
import { TrialSection } from './TrialSection';
import type { AnalysisStart } from './types';
import { Loading, RequestError } from './ui';
import { useOpenDataAssets, useOpenDataConfig } from './useOpenData';

const APP_ID = 'open-data';
const APP_TITLE = 'オープンデータ実証';
const APP_DESCRIPTION = '公開資料を探し、承認済みのファイルを集計・整形できます。';
const TABS = [
  { id: 'catalog', label: 'カタログ' },
  { id: 'analysis', label: '分析' },
  { id: 'cleaning', label: 'データ整形' },
] as const;
type Tab = (typeof TABS)[number]['id'];

const OpenDataWorkspace = ({ canExportMetrics }: { canExportMetrics: boolean }) => {
  const instance = useId();
  const [active, setActive] = useState<Tab>('catalog');
  const [visited, setVisited] = useState<Tab[]>(['catalog']);
  const [handoff, setHandoff] = useState<{ start: AnalysisStart; revision: number }>();
  const assets = useOpenDataAssets(visited.includes('analysis') || visited.includes('cleaning'));
  const selectTab = (next: Tab) => {
    setActive(next);
    setVisited((previous) => (previous.includes(next) ? previous : [...previous, next]));
  };
  const tabId = (tab: Tab) => `${instance}-${tab}-tab`;
  const panelId = (tab: Tab) => `${instance}-${tab}-panel`;
  const openAnalysis = (start: AnalysisStart) => {
    setHandoff((previous) => ({ start, revision: (previous?.revision ?? 0) + 1 }));
    if (assets.data || assets.error) void assets.mutate();
    selectTab('analysis');
    // Both tab buttons are mounted even when the analysis panel is hidden.
    document.getElementById(tabId('analysis'))?.focus();
  };
  const onTabKey = (event: KeyboardEvent<HTMLButtonElement>, index: number) => {
    let target: number;
    switch (event.key) {
      case 'ArrowLeft':
        target = (index + TABS.length - 1) % TABS.length;
        break;
      case 'ArrowRight':
        target = (index + 1) % TABS.length;
        break;
      case 'Home':
        target = 0;
        break;
      case 'End':
        target = TABS.length - 1;
        break;
      default:
        return;
    }
    event.preventDefault();
    const next = TABS[target].id;
    selectTab(next);
    document.getElementById(tabId(next))?.focus();
  };

  return (
    <>
      <div
        role='tablist'
        aria-label='オープンデータの操作'
        className='flex border-b border-solid-gray-300'
      >
        {TABS.map(({ id, label }, index) => (
          <button
            key={id}
            id={tabId(id)}
            type='button'
            role='tab'
            aria-selected={active === id}
            aria-controls={panelId(id)}
            tabIndex={active === id ? 0 : -1}
            onClick={() => selectTab(id)}
            onKeyDown={(event) => onTabKey(event, index)}
            className={`-mb-px border-b-2 px-3 py-2 font-semibold focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-blue-900 ${
              active === id
                ? 'border-blue-900 text-blue-900'
                : 'border-transparent text-solid-gray-700 hover:bg-solid-gray-100'
            }`}
          >
            {label}
          </button>
        ))}
      </div>
      {TABS.map(({ id }) => (
        <div
          key={id}
          id={panelId(id)}
          role='tabpanel'
          aria-labelledby={tabId(id)}
          hidden={active !== id}
          className='min-w-0'
        >
          {visited.includes(id) &&
            (id === 'catalog' ? (
              <CatalogTab onAnalyze={openAnalysis} />
            ) : assets.error ? (
              <RequestError error={assets.error} retry={() => void assets.mutate()} />
            ) : assets.data ? (
              id === 'analysis' ? (
                <AnalysisTab
                  key={handoff?.revision}
                  assets={assets.data.items}
                  start={handoff?.start}
                />
              ) : (
                <CleaningTab assets={assets.data.items} />
              )
            ) : (
              <Loading />
            ))}
        </div>
      ))}
      <TrialSection canExportMetrics={canExportMetrics} />
    </>
  );
};

export const OpenDataPage = () => {
  const { activeTenantId } = useMyTenants();
  const { documentTitle } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    APP_ID,
    APP_TITLE,
    APP_DESCRIPTION,
  );
  const config = useOpenDataConfig();
  return (
    <LayoutBody>
      <PageTitle title={documentTitle} />
      <div className='mx-auto flex w-full max-w-(--page-width) flex-col gap-5 p-4 sm:p-6 lg:p-8'>
        <ManagedAppHeader
          teamId={COMMON_EXAPPS_TEAM_ID}
          exAppId={APP_ID}
          fallbackTitle={APP_TITLE}
          fallbackDescription={APP_DESCRIPTION}
          fallbackHowTo={
            <p>
              カタログではキーワードや自然文で公開資料を探し、出典を確認して分析に進めます。集計案や整形のプレビューは、内容を確認してから実行・ダウンロードしてください。
            </p>
          }
        />
        {config.error ? (
          <RequestError error={config.error} retry={() => void config.mutate()} />
        ) : config.data ? (
          config.data.enabled ? (
            <OpenDataWorkspace
              key={activeTenantId}
              canExportMetrics={config.data.canExportMetrics === true}
            />
          ) : (
            <p role='status'>オープンデータサービスは現在利用できません。</p>
          )
        ) : (
          <Loading />
        )}
      </div>
    </LayoutBody>
  );
};
