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
import { HOIKU_EXAPP_ID } from '@/layout/navItems';
import type { HoikuCase, HoikuMapping, HoikuSummary } from './types';
import { useHoikuActions, useHoikuConfig, useHoikuList } from './useHoiku';

const PANES = [
  { id: 'list' as const, label: '案件一覧' },
  { id: 'data' as const, label: 'データ' },
  { id: 'run' as const, label: '選考' },
  { id: 'result' as const, label: '結果' },
];

type HoikuPane = (typeof PANES)[number]['id'];

const VIEW_KEY = 'hoiku-last-view';

const SIBLING_RULES = [
  ['1', '同保同時', 'きょうだい全員が同じ保育所へ、同じ月から入る'],
  ['2', '同保順次（上）', '同じ保育所を優先する。月がずれてもよい。上の子だけの入所は認める'],
  ['3', '同保順次（下）', '同じ保育所を優先する。月がずれてもよい。下の子だけの入所は認める'],
  ['4', '別保同時', '同じ保育所を優先する。別々の保育所でもよい。全員が同じ月に入る'],
  ['5', '別保順次（同）', '同じ保育所を優先する。別々でも、月がずれてもよい'],
  ['6', '別保同時（希望順）', '各自の希望順で割り当てる。全員が同じ月に入る'],
  ['7', '別保順次（希望順）', '各自の希望順で割り当てる。月がずれてもよい'],
] as const;

const FILE_PICKERS: {
  kind: 'children' | 'daycares' | 'combination';
  label: string;
  required: boolean;
  description: string;
}[] = [
  {
    kind: 'children',
    label: '申込者データ',
    required: true,
    description:
      '申請する児童の一覧です。1行が1人で、点数、希望する保育所、転園、きょうだい条件を書きます。',
  },
  {
    kind: 'daycares',
    label: '保育所データ',
    required: true,
    description: '選考する保育所の一覧です。1行が1園で、0歳から5歳までの募集人数を書きます。',
  },
  {
    kind: 'combination',
    label: '組み合わせデータ',
    required: false,
    description:
      'きょうだいの入り方を、世帯ごとに順位付きで指定するときだけ使います。使わない場合は選ばなくて構いません。',
  },
];

const MAPPING_GROUPS: {
  section: 'children' | 'daycares';
  title: string;
  fields: { key: string; label: string }[];
}[] = [
  {
    section: 'children',
    title: '申込者データ',
    fields: [
      { key: 'child_id', label: '申請者番号の列名' },
      { key: 'household_id', label: '世帯番号の列名' },
      { key: 'age', label: '年齢の列名' },
      { key: 'score_prefix', label: '点数の列名' },
      { key: 'preference_prefix', label: '希望保育所の列名' },
      { key: 'enrolled_daycare_id', label: '在籍保育所IDの列名' },
      { key: 'sibling_pattern', label: 'きょうだいパターンの列名' },
    ],
  },
  {
    section: 'daycares',
    title: '保育所データ',
    fields: [
      { key: 'daycare_id', label: '保育所IDの列名' },
      { key: 'daycare_name', label: '保育所名の列名' },
      { key: 'capacity_prefix', label: '募集人数の列名' },
    ],
  },
];

const readView = (): { id: string | null; pane: HoikuPane } => {
  try {
    const raw = sessionStorage.getItem(VIEW_KEY);
    if (!raw) return { id: null, pane: 'list' };
    const parsed = JSON.parse(raw) as { id?: unknown; pane?: unknown };
    const pane = PANES.some((tab) => tab.id === parsed.pane) ? (parsed.pane as HoikuPane) : 'list';
    const id = typeof parsed.id === 'string' && parsed.id ? parsed.id : null;
    if (pane !== 'list' && !id) return { id: null, pane: 'list' };
    return { id, pane };
  } catch {
    return { id: null, pane: 'list' };
  }
};

const cloneMapping = (mapping: HoikuMapping): HoikuMapping => ({
  children: { ...mapping.children },
  daycares: { ...mapping.daycares },
  output: { ...mapping.output },
  combination: { ...mapping.combination },
});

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
  const base = `選考 ${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const titles = new Set(existing.map((item) => item.title));
  if (!titles.has(base)) return base;
  let index = 2;
  while (titles.has(`${base} (${index})`)) index += 1;
  return `${base} (${index})`;
};

const caseStatus = (item: HoikuSummary) => {
  if (item.matched) return `${item.applied}人中${item.assigned}人`;
  if (item.valid) return 'データ確認済み';
  return '未実施';
};

const SIBLING_LABELS: Record<string, string> = {
  '1': '同保同時',
  '2': '同保順次（上）',
  '3': '同保順次（下）',
  '4': '別保同時',
  '5': '別保順次（同）',
  '6': '別保同時（希）',
  '7': '別保順次（希）',
};

const siblingLabel = (value?: string) => {
  if (!value) return '—';
  return SIBLING_LABELS[value] || value;
};

const HoikuFilePicker = ({
  label,
  required,
  description,
  filename,
  disabled,
  onFile,
  onDownload,
}: {
  label: string;
  required: boolean;
  description: string;
  filename: string;
  disabled?: boolean;
  onFile: (event: ChangeEvent<HTMLInputElement>) => void;
  onDownload?: () => void;
}) => {
  const inputRef = useRef<HTMLInputElement>(null);
  return (
    <div className='rounded-8 border border-solid-gray-300 p-4'>
      <div className='flex flex-wrap items-center gap-2'>
        <span className='text-std-16B-150'>{label}</span>
        <span className='text-dns-14N-130 text-solid-gray-600'>{required ? '必須' : '任意'}</span>
      </div>
      <p className='mt-1 text-dns-14N-130 text-solid-gray-600'>{description}</p>
      <div className='mt-3 flex flex-wrap items-center gap-3'>
        <input
          ref={inputRef}
          type='file'
          accept='.csv,.xlsx,.xls,.xlsm,.xlsb'
          className='sr-only'
          disabled={disabled}
          onChange={onFile}
        />
        <Button
          type='button'
          variant='outline'
          size='sm'
          aria-disabled={disabled || undefined}
          onClick={() => inputRef.current?.click()}
        >
          {filename ? 'ファイルを変更' : 'ファイルを選択'}
        </Button>
        {filename && onDownload ? (
          <Button
            type='button'
            variant='outline'
            size='sm'
            aria-disabled={disabled || undefined}
            onClick={onDownload}
          >
            ダウンロード
          </Button>
        ) : null}
        <p className='min-w-0 break-all text-dns-14N-130 text-solid-gray-700'>
          {filename ? `登録済み: ${filename}` : '選択されていません'}
        </p>
      </div>
    </div>
  );
};

export const HoikuPage = () => {
  const { config, isLoading, unavailable } = useHoikuConfig();
  const enabled = config?.enabled === true;
  const dataRules = config?.dataRules;
  const { items, mutate, isLoading: listLoading } = useHoikuList(enabled);
  const actions = useHoikuActions();
  const meta = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    HOIKU_EXAPP_ID,
    '保育所入所選考',
    '申込者データと保育所データから、点数・転園・きょうだい条件を守って入所先を割り当てます。',
  );
  const initial = useMemo(() => readView(), []);
  const [pane, setPane] = useState<HoikuPane>(initial.pane);
  const [current, setCurrent] = useState<HoikuCase | null>(null);
  const [newName, setNewName] = useState('');
  const [listTitles, setListTitles] = useState<Record<string, string>>({});
  const [mapping, setMapping] = useState<HoikuMapping | null>(null);
  const [helpOpen, setHelpOpen] = useState(false);

  useEffect(() => {
    sessionStorage.setItem(VIEW_KEY, JSON.stringify({ id: current?.id ?? null, pane }));
  }, [current?.id, pane]);

  useEffect(() => {
    if (!enabled || !initial.id) return;
    let cancelled = false;
    void actions.open(initial.id).then((opened) => {
      if (cancelled) return;
      if (!opened) {
        setPane('list');
        return;
      }
      setCurrent(opened);
      setMapping(cloneMapping(opened.mapping));
    });
    return () => {
      cancelled = true;
    };
    // 保存していた案件は最初の一度だけ開く。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, initial.id]);

  const applyCase = (next: HoikuCase | null) => {
    setCurrent(next);
    if (next) {
      setMapping(cloneMapping(next.mapping));
    }
    void mutate();
  };

  const openCase = async (item: HoikuSummary, nextPane: HoikuPane = 'data') => {
    const opened = await actions.open(item.id);
    if (!opened) return;
    applyCase(opened);
    setPane(nextPane);
  };

  const onCreate = async () => {
    const name = newName.trim();
    if (!name || actions.busy) return;
    const created = await actions.createCase(name);
    if (!created) return;
    setNewName('');
    applyCase(created);
    setPane('data');
  };

  const onSaveListTitle = async (id: string) => {
    const currentTitle = items.find((item) => item.id === id)?.title ?? '';
    const next = (listTitles[id] ?? currentTitle).trim();
    if (!next || next === currentTitle) {
      setListTitles((prev) => {
        const copy = { ...prev };
        delete copy[id];
        return copy;
      });
      return;
    }
    const renamed = await actions.rename(id, next);
    if (!renamed) return;
    if (current?.id === id) applyCase(renamed);
    else void mutate();
    setListTitles((prev) => {
      const copy = { ...prev };
      delete copy[id];
      return copy;
    });
  };

  const onFile = async (kind: string, event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!current || !file) return;
    const uploaded = await actions.upload(current.id, kind, file);
    if (uploaded) applyCase(uploaded);
  };

  return (
    <LayoutBody>
      <PageTitle title={meta.documentTitle} />
      <div className='mx-auto flex min-h-0 w-full max-w-(--page-width) flex-1 flex-col px-4 py-2 lg:px-6'>
        <div className='shrink-0'>
          <BreadcrumbsNav
            items={[
              { label: 'ホーム', to: '/' },
              { label: meta.title },
            ]}
          />
          <div className='mt-1 flex min-w-0 items-center gap-3'>
            <div className='flex min-w-0 flex-1 items-center gap-3'>
              <h1 className='min-w-0 shrink-0 text-std-16B-170 text-solid-gray-900'>{meta.title}</h1>
              {meta.description ? (
                <p
                  className='min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600'
                  title={meta.description}
                >
                  {meta.description}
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
            <p>保育所入所選考は止まっています。</p>
            <p>{config?.error}</p>
            <pre className='mt-2 overflow-auto bg-solid-gray-50 p-3 text-dns-14N-130'>
              docker compose --profile hoiku up -d{'\n'}# または .env に COMPOSE_PROFILES=hoiku
            </pre>
          </div>
        ) : null}

        {enabled ? (
          <>
            <div className='mt-3 flex shrink-0 items-end justify-between gap-3 border-b border-solid-gray-300'>
              <div className='min-w-0 overflow-x-auto'>
                <div className='flex w-max gap-1' role='tablist'>
                  {PANES.map((tab) => (
                    <button
                      key={tab.id}
                      type='button'
                      role='tab'
                      aria-selected={pane === tab.id}
                      disabled={tab.id !== 'list' && !current}
                      onClick={() => setPane(tab.id)}
                      className={
                        pane === tab.id
                          ? 'whitespace-nowrap border-b-2 border-blue-900 px-3 py-2 text-std-16B-150 text-blue-900'
                          : 'whitespace-nowrap px-3 py-2 text-std-16N-170 text-solid-gray-700 hover:text-blue-900 disabled:text-solid-gray-400'
                      }
                    >
                      {tab.label}
                    </button>
                  ))}
                </div>
              </div>
              {current ? (
                <p className='hidden min-w-0 shrink truncate pb-2 text-dns-14N-130 text-solid-gray-600 sm:block'>
                  選択中: {current.title}
                </p>
              ) : null}
            </div>

            {actions.error ? (
              <p className='mt-3 text-dns-14N-130 text-error-1'>{actions.error}</p>
            ) : null}

            {pane === 'list' ? (
              <section className='flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto py-4'>
                <div className='flex flex-wrap items-end justify-between gap-2'>
                  <h2 className='text-std-18B-160 text-solid-gray-900'>案件一覧</h2>
                  <div className='flex flex-wrap items-end gap-2'>
                    <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                      新規案件名
                      <Input
                        id='hoiku-new-name'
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
                      aria-disabled={!newName.trim() || actions.busy || undefined}
                      onClick={() => void onCreate()}
                    >
                      <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                        <PiFilePlus className='size-4' aria-hidden={true} />
                        作成
                      </span>
                    </Button>
                  </div>
                </div>
                {listLoading ? <p className='text-dns-14N-130'>読み込んでいます。</p> : null}
                <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
                  <table className='w-full min-w-[48rem] border-collapse text-dns-14N-130'>
                    <thead>
                      <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                        <th className='w-3/5 min-w-[20rem] px-3 py-2'>案件名</th>
                        <th className='whitespace-nowrap px-3 py-2'>状態</th>
                        <th className='whitespace-nowrap px-3 py-2'>更新</th>
                        <th className='whitespace-nowrap px-3 py-2 text-right'>操作</th>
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
                        items.map((item) => {
                          const selected = current?.id === item.id;
                          return (
                            <tr
                              key={item.id}
                              aria-current={selected ? 'true' : undefined}
                              className={
                                selected
                                  ? 'border-b border-solid-gray-200 bg-blue-50 last:border-b-0'
                                  : 'border-b border-solid-gray-200 last:border-b-0'
                              }
                            >
                              <td className='w-3/5 min-w-[20rem] px-3 py-2'>
                                <div className='flex min-w-0 items-center gap-2'>
                                  <Input
                                    id={`hoiku-title-${item.id}`}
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
                                    onBlur={() => void onSaveListTitle(item.id)}
                                    onKeyDown={(event) => {
                                      if (event.key === 'Enter') {
                                        event.preventDefault();
                                        event.currentTarget.blur();
                                      }
                                    }}
                                  />
                                  {selected ? (
                                    <span className='shrink-0 rounded-4 bg-blue-100 px-2 py-0.5 text-dns-14N-130 text-blue-900'>
                                      選択中
                                    </span>
                                  ) : null}
                                </div>
                              </td>
                              <td className='whitespace-nowrap px-3 py-2 text-solid-gray-600'>{caseStatus(item)}</td>
                              <td className='whitespace-nowrap px-3 py-2 text-solid-gray-600'>
                                {formatWhen(item.updatedAt)}
                              </td>
                              <td className='whitespace-nowrap px-3 py-2 text-right'>
                                <div className='inline-flex gap-2'>
                                  <Button
                                    type='button'
                                    variant='solid-fill'
                                    size='xs'
                                    onClick={() => void openCase(item)}
                                  >
                                    開く
                                  </Button>
                                  <Button
                                    type='button'
                                    variant='outline'
                                    size='xs'
                                    onClick={() => {
                                      void actions.remove(item.id).then((ok) => {
                                        if (!ok) return;
                                        if (current?.id === item.id) applyCase(null);
                                        void mutate();
                                      });
                                    }}
                                  >
                                    削除
                                  </Button>
                                </div>
                              </td>
                            </tr>
                          );
                        })
                      )}
                    </tbody>
                  </table>
                </div>
              </section>
            ) : null}

            {pane === 'data' && current ? (
              <section className='mt-4 space-y-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>{current.title}</h2>
                <div className='flex flex-wrap gap-2'>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    disabled={actions.busy}
                    onClick={() =>
                      void actions.loadSample(current.id).then((loaded) => {
                        if (loaded) applyCase(loaded);
                      })
                    }
                  >
                    デモデータを入れる
                  </Button>
                </div>
                <p className='whitespace-pre-line text-dns-14N-130 text-solid-gray-600'>
                  {dataRules?.intro ??
                    'CSV または Excel（.csv / .xlsx / .xls / .xlsm / .xlsb）を入れます。デモは架空の一次選考です。45人と8園で、転園、きょうだい条件、組み合わせ指定、定員超過による待機を含みます。'}
                </p>
                {FILE_PICKERS.map((picker) => {
                  const name =
                    picker.kind === 'children'
                      ? current.childrenName
                      : picker.kind === 'daycares'
                        ? current.daycaresName
                        : current.combinationName;
                  return (
                    <HoikuFilePicker
                      key={picker.kind}
                      label={picker.label}
                      required={picker.required}
                      description={picker.description}
                      filename={name}
                      disabled={actions.busy}
                      onFile={(event) => void onFile(picker.kind, event)}
                      onDownload={
                        name
                          ? () => void actions.download(current.id, picker.kind, name)
                          : undefined
                      }
                    />
                  );
                })}
                <section className='rounded-8 border border-solid-gray-300 p-4'>
                  <p className='text-std-16B-150'>データのルール</p>
                  <p className='mt-1 text-dns-14N-130 text-solid-gray-600'>
                    CSV または Excel を使います。1行目が列名です。デモデータと同じ列名なら、下の項目名はそのまま使えます。
                  </p>
                  {dataRules?.sections ? (
                    <div className='mt-4 space-y-4 text-dns-14N-130 text-solid-gray-800'>
                      {dataRules.sections.map((sec, index) => (
                        <div key={sec.heading ?? index}>
                          {sec.heading ? <p className='text-std-16B-150'>{sec.heading}</p> : null}
                          {(sec.paragraphs ?? []).map((text, idx) => (
                            <p key={idx} className={idx === 0 && sec.heading ? 'mt-1' : ''}>
                              {text}
                            </p>
                          ))}
                          {sec.items && sec.items.length > 0 ? (
                            <ul className='mt-2 list-disc space-y-1 pl-5'>
                              {sec.items.map((item, idx) => (
                                <li key={idx}>{item}</li>
                              ))}
                            </ul>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  ) : (
                  <div className='mt-4 space-y-4 text-dns-14N-130 text-solid-gray-800'>
                    <div>
                      <p className='text-std-16B-150'>申込者データ</p>
                      <p className='mt-1'>1行が申請する児童1人です。同じ世帯番号の行はきょうだいとして扱います。</p>
                      <ul className='mt-2 list-disc space-y-1 pl-5'>
                        <li>申請者番号は児童ごとに重ねません。世帯番号とあわせて必須です。</li>
                        <li>年齢は 0 から 5 の整数です。その年齢の募集人数を使います。</li>
                        <li>点数1 は必須で、大きいほど優先します。点数2 以降は希望順位ごとの点数です。空欄なら点数1 を使います。</li>
                        <li>希望保育園ID_1 から順に希望を書きます。少なくとも1園が必要で、保育所データの保育所IDと一致させます。</li>
                        <li>転園希望のときは在籍保育所ID に今の園を書きます。その園は希望列に書きません。入れなかったときは在園継続になります。</li>
                        <li>きょうだいがいる世帯は、きょうだいパターンに 1 から 7 を入れ、同じ世帯では同じ番号にします。</li>
                      </ul>
                    </div>
                    <div>
                      <p className='text-std-16B-150'>保育所データ</p>
                      <p className='mt-1'>1行が1園です。保育所ID は重ねません。</p>
                      <ul className='mt-2 list-disc space-y-1 pl-5'>
                        <li>0歳募集人数 から 5歳募集人数 まで、年齢ごとの空き枠を 0 以上の整数で書きます。</li>
                        <li>募集人数は、その選考で新たに受け入れられる人数です。</li>
                      </ul>
                    </div>
                    <div>
                      <p className='text-std-16B-150'>きょうだいパターン</p>
                      <div className='mt-2 overflow-auto'>
                        <table className='min-w-full text-left text-dns-14N-130'>
                          <thead>
                            <tr className='border-b border-solid-gray-300'>
                              <th className='px-2 py-1'>番号</th>
                              <th className='px-2 py-1'>呼び方</th>
                              <th className='px-2 py-1'>意味</th>
                            </tr>
                          </thead>
                          <tbody>
                            {SIBLING_RULES.map(([id, name, meaning]) => (
                              <tr key={id} className='border-b border-solid-gray-200'>
                                <td className='px-2 py-1'>{id}</td>
                                <td className='px-2 py-1'>{name}</td>
                                <td className='px-2 py-1'>{meaning}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                      <p className='mt-2'>
                        1 から 3 は、きょうだいの希望に共通する保育所が必要です。組み合わせデータを入れた世帯は、パターン番号より組み合わせの順位を使います。
                      </p>
                    </div>
                    <div>
                      <p className='text-std-16B-150'>組み合わせデータ（任意）</p>
                      <p className='mt-1'>
                        きょうだいの入り方を、世帯ごとに順位付きで指定するときに使います。ファミリーコードは世帯番号、宛名コードは申請者番号、希望施設は保育所IDです。総当たり順位は 1 が最優先です。希望施設を空欄にすると、その児童はその組み合わせでは入りません。
                      </p>
                    </div>
                    <p>
                      入れたあとは「選考」でデータ確認をします。列名の不足、番号の重複、存在しない保育所ID、きょうだい条件の不足は、そこで理由が出ます。
                    </p>
                  </div>
                  )}
                </section>
                {mapping ? (
                  <section className='rounded-8 border border-solid-gray-300 p-4'>
                    <p className='text-std-16B-150'>項目名</p>
                    <p className='mt-1 text-dns-14N-130 text-solid-gray-600'>
                      ここは児童や保育所の中身を書く欄ではありません。入れたファイルの1行目にある列名を、選考で使う項目へ対応付けます。帳票の列名が初期値と違うときだけ直します。番号の位置は N で書きます。デモデータは初期値のまま使えます。
                    </p>
                    <div className='mt-4 space-y-5'>
                      {MAPPING_GROUPS.map((group) => (
                        <div key={group.section}>
                          <p className='text-dns-14N-130 text-solid-gray-700'>{group.title}</p>
                          <div className='mt-2 grid gap-3 sm:grid-cols-2'>
                            {group.fields.map((field) => {
                              const inputId = `hoiku-mapping-${group.section}-${field.key}`;
                              return (
                                <label
                                  key={field.key}
                                  htmlFor={inputId}
                                  className='flex min-w-0 flex-col gap-1 text-dns-14N-130 text-solid-gray-700'
                                >
                                  {field.label}
                                  <Input
                                    id={inputId}
                                    blockSize='sm'
                                    className='w-full'
                                    value={mapping[group.section][field.key] || ''}
                                    onChange={(event) =>
                                      setMapping({
                                        ...mapping,
                                        [group.section]: {
                                          ...mapping[group.section],
                                          [field.key]: event.target.value,
                                        },
                                      })
                                    }
                                  />
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      ))}
                    </div>
                    <Button
                      type='button'
                      size='sm'
                      variant='outline'
                      className='mt-4'
                      onClick={() =>
                        void actions.saveMapping(current.id, mapping).then((saved) => {
                          if (saved) applyCase(saved);
                        })
                      }
                    >
                      項目名を保存
                    </Button>
                  </section>
                ) : null}
              </section>
            ) : null}

            {pane === 'run' && current ? (
              <section className='mt-4 space-y-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>{current.title}</h2>
                <p className='text-std-16N-170 leading-7'>
                  先にデータ確認を行い、問題がなければ選考します。点数の高い申込を優先し、転園ときょうだい条件を守ったうえで、割り当て人数ができるだけ多くなる配置を求めます。
                </p>
                <div className='flex flex-wrap gap-2'>
                  <Button
                    type='button'
                    size='sm'
                    variant='outline'
                    disabled={actions.busy}
                    onClick={() =>
                      void actions.validate(current.id).then((checked) => {
                        if (checked) applyCase(checked);
                      })
                    }
                  >
                    データ確認
                  </Button>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    disabled={actions.busy}
                    onClick={() =>
                      void actions.match(current.id).then((matched) => {
                        if (matched) applyCase(matched);
                        if (matched?.result) setPane('result');
                      })
                    }
                  >
                    選考を実行
                  </Button>
                </div>
                {current.validation ? (
                  <div className='rounded-8 border border-solid-gray-300 p-3 text-dns-14N-130'>
                    {current.validation.ok ? (
                      <p>
                        申込者 {current.validation.summary.children_count ?? 0} 人、保育所{' '}
                        {current.validation.summary.daycares_count ?? 0} 園を確認しました。
                      </p>
                    ) : (
                      <ul className='list-disc pl-5'>
                        {current.validation.errors.map((issue, index) => (
                          <li key={`${issue.code ?? 'e'}-${index}`}>{issue.message}</li>
                        ))}
                      </ul>
                    )}
                    {current.validation.warnings.map((warning) => (
                      <p key={warning} className='mt-1 text-amber-800'>
                        {warning}
                      </p>
                    ))}
                  </div>
                ) : null}
              </section>
            ) : null}

            {pane === 'result' && current ? (
              <section className='mt-4 space-y-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>{current.title}</h2>
                {current.result ? (
                  <>
                    <p className='text-std-16N-170 leading-7'>
                      {current.result.applied}人中{current.result.assigned}人に割り当てました。
                      {current.result.unassigned
                        ? ` 待機は ${current.result.unassigned} 人です。`
                        : ''}
                      {current.result.transferBack
                        ? ` 転園できず在園を続ける児童は ${current.result.transferBack} 人です。`
                        : ''}
                    </p>
                    {Object.keys(current.result.byAge || {}).length ? (
                      <div className='overflow-auto'>
                        <table className='min-w-full text-left text-dns-14N-130'>
                          <thead>
                            <tr className='border-b border-solid-gray-300'>
                              <th className='px-2 py-1'>年齢</th>
                              <th className='px-2 py-1'>申込</th>
                              <th className='px-2 py-1'>割当</th>
                            </tr>
                          </thead>
                          <tbody>
                            {Object.entries(current.result.byAge)
                              .sort(([left], [right]) => Number(left) - Number(right))
                              .map(([age, bucket]) => {
                                const applied =
                                  typeof bucket === 'number' ? bucket : (bucket.applied ?? 0);
                                const matched =
                                  typeof bucket === 'number'
                                    ? bucket
                                    : (bucket.matched ?? bucket.assigned ?? 0);
                                return (
                                  <tr key={age} className='border-b border-solid-gray-200'>
                                    <td className='px-2 py-1'>{age}歳</td>
                                    <td className='px-2 py-1'>{applied}</td>
                                    <td className='px-2 py-1'>{matched}</td>
                                  </tr>
                                );
                              })}
                          </tbody>
                        </table>
                      </div>
                    ) : null}
                    <div className='overflow-auto'>
                      <table className='min-w-full text-left text-dns-14N-130'>
                        <thead>
                          <tr className='border-b border-solid-gray-300'>
                            <th className='px-2 py-1'>申請者番号</th>
                            <th className='px-2 py-1'>世帯番号</th>
                            <th className='px-2 py-1'>年齢</th>
                            <th className='px-2 py-1'>点数</th>
                            <th className='px-2 py-1'>きょうだい</th>
                            <th className='px-2 py-1'>在籍</th>
                            <th className='px-2 py-1'>区分</th>
                            <th className='px-2 py-1'>保育所ID</th>
                            <th className='px-2 py-1'>保育所名</th>
                          </tr>
                        </thead>
                        <tbody>
                          {current.result.rows.map((row) => (
                            <tr key={row.childId} className='border-b border-solid-gray-200'>
                              <td className='px-2 py-1'>{row.childId}</td>
                              <td className='px-2 py-1'>{row.householdId}</td>
                              <td className='px-2 py-1'>{row.age}</td>
                              <td className='px-2 py-1'>{row.score || '—'}</td>
                              <td className='px-2 py-1'>{siblingLabel(row.siblingPattern)}</td>
                              <td className='px-2 py-1'>{row.enrolledDaycareId || '—'}</td>
                              <td className='px-2 py-1'>{row.outcome || (row.daycareId ? '割当' : '待機')}</td>
                              <td className='px-2 py-1'>{row.daycareId || '—'}</td>
                              <td className='px-2 py-1'>{row.daycareName || '割当なし'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <Button
                      type='button'
                      size='sm'
                      variant='solid-fill'
                      onClick={() => void actions.download(current.id, 'result', 'matching_result.xlsx')}
                    >
                      Excel をダウンロード
                    </Button>
                  </>
                ) : (
                  <p className='text-dns-14N-130'>まだ選考していません。</p>
                )}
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
            {meta.howToUse ? (
              <ExAppUsageMarkdownRenderer content={meta.howToUse} size='sm' />
            ) : (
              <p>案件を作り、申込者データと保育所データを入れて選考します。</p>
            )}
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </LayoutBody>
  );
};
