import { type ChangeEvent, useEffect, useMemo, useRef, useState } from 'react';
import { PiBookOpenBold, PiFilePlus } from 'react-icons/pi';
import { PageTitle } from '@/components/PageTitle';
import { BreadcrumbsNav } from '@/components/ui/BreadcrumbsNav';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { ExAppUsageMarkdownRenderer } from '@/features/exapp/components/ExAppUsageMarkdownRenderer';
import { useRegisteredAppMeta } from '@/features/exapp/hooks/useRegisteredAppMeta';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { LayoutBody } from '@/layout/LayoutBody';
import { KOYOUBUN_EXAPP_ID } from '@/layout/navItems';
import type { KouyoubunCase, KouyoubunKind, KouyoubunProfile } from './types';
import { useKouyoubunActions, useKouyoubunConfig, useKouyoubunList } from './useKouyoubun';

const PANES = [
  { id: 'list' as const, label: '案件一覧' },
  { id: 'inspect' as const, label: '点検' },
  { id: 'result' as const, label: '結果' },
  { id: 'export' as const, label: '出力' },
];

type Pane = (typeof PANES)[number]['id'];

const VIEW_KEY = 'kouyoubun-last-view';

const PROFILE_LABEL: Record<KouyoubunProfile, string> = {
  strict: '原則型',
  standard: '標準型',
  plain: '読みやすさ型',
};

const KIND_LABEL: Record<KouyoubunKind, string> = {
  auto: '自動',
  normal: '通常の文書',
  speech: '発言の記録',
};

const readView = (): { id: string | null; pane: Pane } => {
  try {
    const raw = sessionStorage.getItem(VIEW_KEY);
    if (!raw) return { id: null, pane: 'list' };
    const parsed = JSON.parse(raw) as { id?: unknown; pane?: unknown };
    const pane = PANES.some((tab) => tab.id === parsed.pane) ? (parsed.pane as Pane) : 'list';
    const id = typeof parsed.id === 'string' && parsed.id ? parsed.id : null;
    if (pane !== 'list' && !id) return { id: null, pane: 'list' };
    return { id, pane };
  } catch {
    return { id: null, pane: 'list' };
  }
};

const formatWhen = (iso?: string) => {
  if (!iso) return '—';
  const date = new Date(iso.includes('T') ? iso : `${iso.replace(' ', 'T')}Z`);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const defaultCaseTitle = (existing: { title: string }[]) => {
  const date = new Date();
  const pad = (value: number) => String(value).padStart(2, '0');
  const base = `点検 ${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const titles = new Set(existing.map((item) => item.title));
  if (!titles.has(base)) return base;
  let index = 2;
  while (titles.has(`${base} (${index})`)) index += 1;
  return `${base} (${index})`;
};

const statusOf = (item: KouyoubunCase) => {
  if (item.fixed) return `修正 ${item.changeCount} 件`;
  if (item.inspected) {
    const summary = item.summary || {};
    return `必須 ${summary.必須 ?? 0}・推奨 ${summary.推奨 ?? 0}・判断 ${summary.判断 ?? 0}`;
  }
  if (item.sourceName) return '未点検';
  return '原稿なし';
};

export const KouyoubunPage = () => {
  const saved = readView();
  const { documentTitle, title, description, howToUse } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    KOYOUBUN_EXAPP_ID,
    '公用文点検',
    '公用文の表記を機械で点検し、一意に決まる直しだけを当てます。',
  );
  const { config, isLoading, unavailable } = useKouyoubunConfig();
  const enabled = config?.enabled === true;
  const { items, mutate } = useKouyoubunList(enabled);
  const actions = useKouyoubunActions();
  const [pane, setPane] = useState<Pane>(saved.pane);
  const [activeId, setActiveId] = useState<string | null>(saved.id);
  const [current, setCurrent] = useState<KouyoubunCase | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [listTitles, setListTitles] = useState<Record<string, string>>({});
  const [draft, setDraft] = useState('');
  const [profile, setProfile] = useState<KouyoubunProfile>('standard');
  const [kind, setKind] = useState<KouyoubunKind>('auto');
  const [noKanji, setNoKanji] = useState(false);
  const [fileName, setFileName] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);

  const showCase = (next: KouyoubunCase) => {
    setCurrent(next);
    setActiveId(next.id);
    setDraft(next.sourceText || '');
    setProfile(next.profile || 'standard');
    setKind(next.kind || 'auto');
    setNoKanji(next.kanji === false);
    setFileName(next.sourceKind === 'file' ? next.sourceName : '');
  };

  useEffect(() => {
    sessionStorage.setItem(VIEW_KEY, JSON.stringify({ id: activeId, pane }));
  }, [activeId, pane]);

  useEffect(() => {
    if (!enabled || !saved.id) return;
    void actions.open(saved.id).then((opened) => {
      if (opened) showCase(opened);
    });
    // 初回だけ、前回開いていた案件を戻す。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled]);

  const findings = current?.inspect?.findings ?? [];
  const summary = current?.inspect?.summary;
  const crumbs = useMemo(() => {
    if (pane !== 'list' && current) {
      return [
        { label: 'ホーム', to: '/' },
        { label: title, onClick: () => setPane('list') },
        { label: current.title },
      ];
    }
    return [{ label: 'ホーム', to: '/' }, { label: title }];
  }, [pane, current, title]);

  const onCreate = async () => {
    const created = await actions.createCase(newName.trim() || defaultCaseTitle(items));
    if (!created) return;
    setNewName('');
    showCase(created);
    setPane('inspect');
    await mutate();
  };

  const onSaveTitle = async (id: string) => {
    const nextTitle = (listTitles[id] ?? '').trim() || '無題';
    const row = items.find((item) => item.id === id);
    if (!row || nextTitle === row.title) return;
    const updated = await actions.rename(id, nextTitle);
    if (!updated) return;
    setListTitles((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (current?.id === id) setCurrent((prev) => (prev ? { ...prev, title: updated.title } : prev));
    await mutate();
  };

  const onOpen = async (id: string) => {
    const opened = await actions.open(id);
    if (!opened) return;
    showCase(opened);
    setPane(opened.inspected ? 'result' : 'inspect');
  };

  const onDelete = async (id: string) => {
    const removed = await actions.remove(id);
    if (!removed) return;
    if (current?.id === id) {
      setCurrent(null);
      setActiveId(null);
      setPane('list');
    }
    await mutate();
  };

  const onInspect = async () => {
    if (!current || actions.busy) return;
    let next = current;
    if (draft.trim() && draft !== (current.sourceText || '')) {
      const savedSource = await actions.savePaste(current.id, draft);
      if (!savedSource) return;
      next = savedSource;
    }
    if (!(next.sourceText || '').trim()) {
      return;
    }
    const inspected = await actions.inspect(next.id, profile, noKanji, kind);
    if (!inspected) return;
    showCase(inspected);
    setPane('result');
    await mutate();
  };

  const onFile = async (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!current || !file) return;
    const savedSource = await actions.saveFile(current.id, file);
    if (!savedSource) return;
    showCase(savedSource);
    setFileName(file.name);
  };

  const onFix = async () => {
    if (!current || actions.busy) return;
    const fixed = await actions.fix(current.id);
    if (!fixed) return;
    showCase(fixed);
    await mutate();
  };

  return (
    <LayoutBody>
      <PageTitle title={documentTitle} />
      <div className='mx-auto flex min-h-0 w-full max-w-(--page-width) flex-1 flex-col overflow-hidden px-4 py-2 lg:px-6'>
        <div className='shrink-0'>
          <BreadcrumbsNav items={crumbs} />
          <div className='mt-1 flex min-w-0 items-center gap-3'>
            <div className='flex min-w-0 flex-1 items-center gap-3'>
              <h1 className='min-w-0 shrink-0 text-std-16B-170 text-solid-gray-900'>{title}</h1>
              {description ? (
                <p
                  className='min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600'
                  title={description}
                >
                  {description}
                </p>
              ) : null}
            </div>
            <Button
              type='button'
              variant='outline'
              size='sm'
              className='inline-flex shrink-0 items-center gap-1'
              onClick={() => setHelpOpen(true)}
            >
              <PiBookOpenBold aria-hidden={true} className='size-4' />
              使い方
            </Button>
          </div>
        </div>

        {isLoading ? <p className='py-3 text-dns-14N-130'>確認しています。</p> : null}
        {unavailable || config?.enabled === false ? (
          <div className='my-3 rounded-8 border border-solid-gray-300 p-4 text-std-16N-170 leading-7'>
            <p>公用文点検は止まっています。</p>
            <p>{config?.error}</p>
            <pre className='mt-2 overflow-auto bg-solid-gray-50 p-3 text-dns-14N-130'>
              docker compose --profile kouyoubun up -d{'\n'}# または .env に COMPOSE_PROFILES=kouyoubun
            </pre>
          </div>
        ) : null}

        {enabled ? (
          <>
            <div className='mt-3 flex shrink-0 items-end justify-between gap-3 border-b border-solid-gray-300'>
              <div className='overflow-x-auto'>
                <div className='flex w-max gap-1' role='tablist'>
                  {PANES.map((tab) => (
                    <button
                      key={tab.id}
                      type='button'
                      role='tab'
                      aria-selected={pane === tab.id}
                      onClick={() => setPane(tab.id)}
                      className={
                        pane === tab.id
                          ? 'whitespace-nowrap border-b-2 border-blue-900 px-3 py-2 text-std-16B-150 text-blue-900'
                          : 'whitespace-nowrap px-3 py-2 text-std-16N-170 text-solid-gray-700 hover:text-blue-900'
                      }
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              </div>
              {current?.inspected && summary ? (
                <p className='shrink-0 pb-2 text-dns-14N-130 text-solid-gray-600'>
                  必須 {summary.必須}・推奨 {summary.推奨}・判断 {summary.判断}
                </p>
              ) : null}
            </div>

            {actions.error ? (
              <p className='shrink-0 py-2 text-std-16N-170 text-error-1' role='alert'>
                {actions.error}
              </p>
            ) : null}

            {pane === 'list' ? (
              <section className='flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto py-4'>
                <div className='flex flex-wrap items-end justify-between gap-2'>
                  <h2 className='text-std-18B-160 text-solid-gray-900'>案件一覧</h2>
                  <div className='flex flex-wrap items-end gap-2'>
                    <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                      新規案件名
                      <Input
                        id='kouyoubun-new-name'
                        blockSize='sm'
                        value={newName}
                        onChange={(event) => setNewName(event.target.value)}
                        placeholder={defaultCaseTitle(items)}
                        className='w-64'
                      />
                    </label>
                    <Button
                      type='button'
                      variant='solid-fill'
                      size='sm'
                      aria-disabled={actions.busy || undefined}
                      onClick={() => {
                        if (actions.busy) return;
                        void onCreate();
                      }}
                    >
                      <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                        <PiFilePlus className='size-4' aria-hidden={true} />
                        作成
                      </span>
                    </Button>
                  </div>
                </div>
                <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
                  <table className='w-full min-w-[40rem] border-collapse text-dns-14N-130'>
                    <thead>
                      <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                        <th className='w-3/5 min-w-[20rem] px-3 py-2'>案件名</th>
                        <th className='px-3 py-2'>状態</th>
                        <th className='px-3 py-2'>更新</th>
                        <th className='px-3 py-2 text-right'>操作</th>
                      </tr>
                    </thead>
                    <tbody>
                      {items.length === 0 ? (
                        <tr>
                          <td colSpan={4} className='px-3 py-6 text-center text-solid-gray-500'>
                            案件がありません。右上から作成してください。
                          </td>
                        </tr>
                      ) : (
                        items.map((item) => (
                          <tr key={item.id} className='border-b border-solid-gray-200'>
                            <td className='w-3/5 min-w-[20rem] px-3 py-2'>
                              <Input
                                id={`kouyoubun-title-${item.id}`}
                                blockSize='sm'
                                className='w-full min-w-0'
                                aria-label='案件名'
                                value={listTitles[item.id] ?? item.title}
                                onChange={(event) =>
                                  setListTitles((prev) => ({
                                    ...prev,
                                    [item.id]: event.target.value,
                                  }))
                                }
                                onBlur={() => void onSaveTitle(item.id)}
                              />
                            </td>
                            <td className='px-3 py-2 text-solid-gray-600'>{statusOf(item)}</td>
                            <td className='px-3 py-2 text-solid-gray-600'>
                              {formatWhen(item.updatedAt)}
                            </td>
                            <td className='px-3 py-2 text-right'>
                              <div className='inline-flex gap-2'>
                                <Button
                                  type='button'
                                  variant='solid-fill'
                                  size='xs'
                                  onClick={() => void onOpen(item.id)}
                                >
                                  開く
                                </Button>
                                <Button
                                  type='button'
                                  variant='outline'
                                  size='xs'
                                  onClick={() => void onDelete(item.id)}
                                >
                                  削除
                                </Button>
                              </div>
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}

            {pane !== 'list' && !current ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                「案件一覧」タブから案件を開いてください。
              </div>
            ) : null}

            {pane === 'inspect' && current ? (
              <section className='flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto py-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>{current.title}</h2>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  本文を貼るか、ファイルを入れて点検します。結果は候補です。最終判断は人が行います。
                </p>
                <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                  本文
                  <textarea
                    className='min-h-[16rem] w-full rounded-8 border border-solid-gray-420 bg-white px-3 py-2 text-std-16N-170 text-solid-gray-900'
                    value={draft}
                    onChange={(event) => setDraft(event.target.value)}
                  />
                </label>
                <div className='flex flex-col gap-1'>
                  <span className='text-dns-14N-130 text-solid-gray-700'>ファイル</span>
                  <div className='flex flex-wrap items-center gap-3'>
                    <input
                      ref={fileInputRef}
                      type='file'
                      accept='.txt,.md,.docx,.pdf,text/plain,text/markdown,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document'
                      className='sr-only'
                      onChange={(event) => void onFile(event)}
                    />
                    <Button
                      type='button'
                      variant='outline'
                      size='sm'
                      aria-disabled={actions.busy || undefined}
                      onClick={() => {
                        if (actions.busy) return;
                        fileInputRef.current?.click();
                      }}
                    >
                      {fileName || current.sourceName ? 'ファイルを変更' : 'ファイルを選択'}
                    </Button>
                    <p className='min-w-0 break-all text-dns-14N-130 text-solid-gray-700'>
                      {fileName || current.sourceName
                        ? `原稿: ${fileName || current.sourceName}`
                        : '選択されていません'}
                    </p>
                  </div>
                </div>
                <div className='grid gap-3 md:grid-cols-3'>
                  <label className='flex flex-col gap-1 text-dns-14N-130'>
                    型
                    <select
                      className='h-10 rounded-8 border border-solid-gray-600 bg-white px-3 text-dns-14N-130'
                      value={profile}
                      onChange={(event) => setProfile(event.target.value as KouyoubunProfile)}
                    >
                      {Object.entries(PROFILE_LABEL).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className='flex flex-col gap-1 text-dns-14N-130'>
                    文書の種類
                    <select
                      className='h-10 rounded-8 border border-solid-gray-600 bg-white px-3 text-dns-14N-130'
                      value={kind}
                      onChange={(event) => setKind(event.target.value as KouyoubunKind)}
                    >
                      {Object.entries(KIND_LABEL).map(([value, label]) => (
                        <option key={value} value={value}>
                          {label}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className='flex items-center gap-2 pt-6 text-dns-14N-130'>
                    <input
                      type='checkbox'
                      checked={noKanji}
                      onChange={(event) => setNoKanji(event.target.checked)}
                    />
                    表外漢字の点検をしない
                  </label>
                </div>
                <div>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    aria-disabled={actions.busy || (!draft.trim() && !current.sourceText) || undefined}
                    onClick={() => {
                      if (actions.busy) return;
                      void onInspect();
                    }}
                  >
                    {actions.busy ? '点検しています' : '点検する'}
                  </Button>
                </div>
              </section>
            ) : null}

            {pane === 'result' && current && !current.inspected ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                点検が終わってから、指摘を見られます。
              </div>
            ) : null}

            {pane === 'result' && current?.inspect ? (
              <section className='flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto py-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>結果</h2>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  {PROFILE_LABEL[current.profile]}で点検しました。指摘は候補です。
                  {current.inspect.kind === 'speech' ? ' 発言の記録として扱っています。' : ''}
                </p>
                <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
                  <table className='w-full min-w-[48rem] border-collapse text-dns-14N-130'>
                    <thead>
                      <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                        <th className='px-3 py-2'>箇所</th>
                        <th className='px-3 py-2'>区分</th>
                        <th className='px-3 py-2'>現状</th>
                        <th className='px-3 py-2'>直し案</th>
                        <th className='px-3 py-2'>項番</th>
                      </tr>
                    </thead>
                    <tbody>
                      {findings.length === 0 ? (
                        <tr>
                          <td colSpan={5} className='px-3 py-6 text-center text-solid-gray-500'>
                            機械で拾える指摘はありません。
                          </td>
                        </tr>
                      ) : (
                        findings.map((item, index) => (
                          <tr key={`${item.line}-${item.col}-${item.rule}-${index}`} className='border-b border-solid-gray-200'>
                            <td className='whitespace-nowrap px-3 py-2'>
                              {item.line}:{item.col}
                            </td>
                            <td className='px-3 py-2'>{item.severity}</td>
                            <td className='px-3 py-2'>{item.text}</td>
                            <td className='px-3 py-2'>{item.suggestion}</td>
                            <td className='px-3 py-2'>{item.ref}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
                {current.inspect.keigo?.length ? (
                  <div>
                    <h3 className='text-std-16B-170 text-solid-gray-900'>敬語の回数</h3>
                    <ul className='mt-2 text-dns-14N-130 text-solid-gray-700'>
                      {current.inspect.keigo.map((item) => (
                        <li key={item.word}>
                          {item.word}: {item.count} 回{item.over ? '（多用）' : ''}
                        </li>
                      ))}
                    </ul>
                  </div>
                ) : null}
              </section>
            ) : null}

            {pane === 'export' && current && !current.inspected ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                点検が終わってから、機械修正できます。
              </div>
            ) : null}

            {pane === 'export' && current?.inspected ? (
              <section className='flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto py-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>出力</h2>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  一意に決まる表記だけを直します。入力の原稿は書き換えません。
                </p>
                <div className='flex flex-wrap gap-2'>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    aria-disabled={actions.busy || undefined}
                    onClick={() => {
                      if (actions.busy) return;
                      void onFix();
                    }}
                  >
                    {actions.busy ? '直しています' : '機械修正する'}
                  </Button>
                  {current.sourceName ? (
                    <Button
                      type='button'
                      size='sm'
                      variant='outline'
                      onClick={() =>
                        void actions.download(current.id, 'source', current.sourceName || 'source.txt')
                      }
                    >
                      原稿を保存
                    </Button>
                  ) : null}
                  {current.fix?.fixed ? (
                    <Button
                      type='button'
                      size='sm'
                      variant='outline'
                      onClick={() =>
                        void actions.download(current.id, 'fixed', `${current.title}-fixed.txt`)
                      }
                    >
                      直した全文を保存
                    </Button>
                  ) : null}
                </div>
                {current.fix ? (
                  <>
                    <p className='text-dns-14N-130 text-solid-gray-600'>
                      変更 {current.fix.changeCount} 件。残った指摘は必須 {current.fix.summary.必須}
                      ・推奨 {current.fix.summary.推奨}・判断 {current.fix.summary.判断} です。
                    </p>
                    <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
                      <table className='w-full min-w-[36rem] border-collapse text-dns-14N-130'>
                        <thead>
                          <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                            <th className='px-3 py-2'>行</th>
                            <th className='px-3 py-2'>変更前</th>
                            <th className='px-3 py-2'>変更後</th>
                            <th className='px-3 py-2'>規則</th>
                          </tr>
                        </thead>
                        <tbody>
                          {current.fix.changes.length === 0 ? (
                            <tr>
                              <td colSpan={4} className='px-3 py-6 text-center text-solid-gray-500'>
                                機械で直せる箇所はありません。
                              </td>
                            </tr>
                          ) : (
                            current.fix.changes.map((item, index) => (
                              <tr key={`${item.line}-${index}`} className='border-b border-solid-gray-200'>
                                <td className='px-3 py-2'>{item.line}</td>
                                <td className='px-3 py-2'>{item.before}</td>
                                <td className='px-3 py-2'>{item.after}</td>
                                <td className='px-3 py-2'>{item.rule}</td>
                              </tr>
                            ))
                          )}
                        </tbody>
                      </table>
                    </div>
                    <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                      直した全文
                      <textarea
                        readOnly
                        className='min-h-[16rem] w-full rounded-8 border border-solid-gray-420 bg-solid-gray-50 px-3 py-2 text-std-16N-170 text-solid-gray-900'
                        value={current.fix.fixed}
                      />
                    </label>
                  </>
                ) : null}
              </section>
            ) : null}
          </>
        ) : null}
      </div>

      <CustomDialog isOpen={helpOpen} onClose={() => setHelpOpen(false)}>
        <CustomDialogPanel className='max-w-2xl'>
          <CustomDialogHeader hasClose onClose={() => setHelpOpen(false)}>
            使い方
          </CustomDialogHeader>
          <CustomDialogBody>
            {howToUse ? (
              <ExAppUsageMarkdownRenderer content={howToUse} size='sm' />
            ) : (
              <div className='flex flex-col gap-2 text-std-16N-170 text-solid-gray-700'>
                <p>・「案件一覧」で案件名を付けて作ります。名前は一覧の欄で変えられます。</p>
                <p>・「点検」で本文を貼るか、ファイルを入れ、型を選んで点検します。</p>
                <p>・「結果」で指摘を見ます。候補であり、最終判断は人が行います。</p>
                <p>・「出力」で一意に決まる表記だけを機械修正し、直した全文を保存します。</p>
                <p>・この機能は非公式の補助です。自団体の公用文規程を優先してください。</p>
              </div>
            )}
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </LayoutBody>
  );
};
