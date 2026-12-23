import {
  type ChangeEvent,
  type ReactNode,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { createPortal } from 'react-dom';
import {
  PiBookOpenBold,
  PiCaretDoubleLeft,
  PiCaretDoubleRight,
  PiCaretLeft,
  PiCaretLineLeft,
  PiCaretLineRight,
  PiCaretRight,
  PiFilePlus,
} from 'react-icons/pi';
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
import { DOC_DIFF_EXAPP_ID } from '@/layout/navItems';
import { teamApi } from '@/lib/fetcher';
import type {
  DocdiffBlock,
  DocdiffItem,
  DocdiffJudgment,
  DocdiffOptions,
  DocdiffResult,
} from './types';
import { useDocdiffActions, useDocdiffConfig, useDocdiffList } from './useDocdiff';

const KIND_LABEL = { change: '変更', insert: '追加', delete: '削除', move: '移動' } as const;
const IMAGE_MARK = '［画像］';
const JUDGMENT_CLASS: Record<string, string> = {
  意味が変わっている: 'bg-rose-100 text-rose-900',
  意味は同じ: 'bg-solid-gray-100 text-solid-gray-800',
  読み取りの疑い: 'bg-amber-100 text-amber-900',
};

const JudgmentNote = ({ judgment }: { judgment?: DocdiffJudgment }) => {
  if (!judgment?.label) {
    return judgment?.error ? (
      <p className='text-dns-14N-130 text-solid-gray-600'>判定できませんでした。</p>
    ) : null;
  }
  return (
    <div className='text-dns-14N-130'>
      <span className={`inline-block rounded px-2 py-0.5 ${JUDGMENT_CLASS[judgment.label] || ''}`}>
        {judgment.label}
      </span>
      {judgment.group ? (
        <p className='mt-1 text-solid-gray-700'>近くの追加と削除をまとめて見ました。</p>
      ) : null}
      {judgment.note ? <p className='mt-1 text-solid-gray-700'>{judgment.note}</p> : null}
    </div>
  );
};

const defaultOptions: DocdiffOptions = {
  ignoreNumbering: true,
  wordRevisions: 'accepted',
  includeChrome: false,
};

const PANES = [
  { id: 'list' as const, label: '比較一覧' },
  { id: 'compare' as const, label: '比較' },
  { id: 'result' as const, label: '結果' },
  { id: 'export' as const, label: '出力' },
];

type DocdiffPane = (typeof PANES)[number]['id'];

const VIEW_KEY = 'docdiff-last-view';

const readView = (): { id: string | null; pane: DocdiffPane } => {
  try {
    const raw = sessionStorage.getItem(VIEW_KEY);
    if (!raw) return { id: null, pane: 'list' };
    const parsed = JSON.parse(raw) as { id?: unknown; pane?: unknown };
    const pane = PANES.some((tab) => tab.id === parsed.pane)
      ? (parsed.pane as DocdiffPane)
      : 'list';
    const id = typeof parsed.id === 'string' && parsed.id ? parsed.id : null;
    if (pane !== 'list' && !id) return { id: null, pane: 'list' };
    return { id, pane };
  } catch {
    return { id: null, pane: 'list' };
  }
};

const todayText = () => {
  const date = new Date();
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
};

const adoptedOf = (diff: DocdiffItem) => {
  if (typeof diff.adopted === 'boolean') return diff.adopted;
  if (diff.kind === 'move') return false;
  const label = diff.judgment?.label || '';
  if (label === '意味は同じ' || label === '読み取りの疑い') return false;
  return true;
};

const clipText = (text: string) => {
  const flat = text.replace(/\s+/g, ' ').trim();
  if (flat.length <= 80) return flat || '（空）';
  return `${flat.slice(0, 80)}…`;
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
  const base = `比較 ${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const titles = new Set(existing.map((item) => item.title));
  if (!titles.has(base)) return base;
  let index = 2;
  while (titles.has(`${base} (${index})`)) index += 1;
  return `${base} (${index})`;
};

const diffTotal = (counts?: { change: number; insert: number; delete: number } | null) =>
  counts ? counts.change + counts.insert + counts.delete : 0;

const FilePick = ({
  label,
  filename,
  registered,
  disabled,
  onFile,
  onDownload,
}: {
  label: string;
  filename: string;
  registered?: string;
  disabled?: boolean;
  onFile: (file: File | null) => void;
  onDownload?: () => void;
}) => {
  const inputRef = useRef<HTMLInputElement>(null);
  const onChange = (event: ChangeEvent<HTMLInputElement>) => {
    onFile(event.target.files?.[0] ?? null);
    event.target.value = '';
  };
  return (
    <div className='flex flex-col gap-1'>
      <span className='text-dns-14N-130 text-solid-gray-700'>{label}</span>
      <div className='flex flex-wrap items-center gap-3'>
        <input
          ref={inputRef}
          type='file'
          accept='.docx,.pdf,application/pdf'
          className='sr-only'
          disabled={disabled}
          onChange={onChange}
        />
        <Button
          type='button'
          variant='outline'
          size='sm'
          aria-disabled={disabled || undefined}
          onClick={() => inputRef.current?.click()}
        >
          {filename || registered ? 'ファイルを変更' : 'ファイルを選択'}
        </Button>
        <p className='min-w-0 break-all text-dns-14N-130 text-solid-gray-700'>
          {filename
            ? `選択中: ${filename}`
            : registered
              ? `登録済み: ${registered}`
              : '選択されていません'}
        </p>
        {registered && !filename && onDownload ? (
          <Button type='button' variant='outline' size='xs' onClick={onDownload}>
            ダウンロード
          </Button>
        ) : null}
      </div>
    </div>
  );
};

const Highlighted = ({
  text,
  spans,
  tone,
}: {
  text: string;
  spans: number[][];
  tone: 'old' | 'new';
}) => {
  if (!spans.length) return <>{text}</>;
  const pieces: ReactNode[] = [];
  let cursor = 0;
  [...spans]
    .sort((a, b) => a[0] - b[0])
    .forEach(([start, end], index) => {
      if (start > cursor) pieces.push(text.slice(cursor, start));
      pieces.push(
        <mark
          key={`${start}-${index}`}
          className={
            tone === 'old'
              ? 'bg-rose-100 underline decoration-rose-700 decoration-2'
              : 'bg-emerald-100 underline decoration-emerald-700 decoration-2'
          }
        >
          {text.slice(start, end)}
        </mark>,
      );
      cursor = Math.max(cursor, end);
    });
  if (cursor < text.length) pieces.push(text.slice(cursor));
  return <>{pieces}</>;
};

const blockMap = (blocks: DocdiffBlock[]) => new Map(blocks.map((block) => [block.id, block]));

const WordPicture = ({
  comparisonId,
  side,
  index,
}: {
  comparisonId: string;
  side: 'old' | 'new';
  index: number;
}) => {
  const [url, setUrl] = useState('');
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    let objectUrl = '';
    setFailed(false);
    setUrl('');
    void teamApi
      .getBlob(`docdiff/comparisons/${comparisonId}/images/${side}/${index}`)
      .then(({ blob }) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => {
        if (!cancelled) setFailed(true);
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [comparisonId, side, index]);
  if (failed) return <span>{IMAGE_MARK}</span>;
  if (!url) return null;
  return (
    <img
      src={url}
      alt=''
      className='my-2 block max-h-80 max-w-full rounded border border-solid-gray-300 bg-white'
      onError={() => setFailed(true)}
    />
  );
};

const MarkedText = ({
  text,
  images,
  comparisonId,
  side,
  spans,
  tone,
}: {
  text: string;
  images: number[];
  comparisonId: string;
  side: 'old' | 'new';
  spans: number[][];
  tone: 'old' | 'new';
}) => {
  if (!text.includes(IMAGE_MARK)) {
    return <Highlighted text={text} spans={spans} tone={tone} />;
  }
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let imageCursor = 0;
  let key = 0;
  while (cursor < text.length) {
    const at = text.indexOf(IMAGE_MARK, cursor);
    const end = at === -1 ? text.length : at;
    if (end > cursor) {
      const slice = text.slice(cursor, end);
      const local = spans
        .map(([start, stop]) => [start - cursor, stop - cursor])
        .filter(([start, stop]) => stop > 0 && start < slice.length)
        .map(([start, stop]) => [Math.max(0, start), Math.min(slice.length, stop)]);
      nodes.push(<Highlighted key={key} text={slice} spans={local} tone={tone} />);
      key += 1;
    }
    if (at === -1) break;
    const imageIndex = images[imageCursor];
    imageCursor += 1;
    nodes.push(
      imageIndex == null ? (
        <span key={key}>{IMAGE_MARK}</span>
      ) : (
        <WordPicture key={key} comparisonId={comparisonId} side={side} index={imageIndex} />
      ),
    );
    key += 1;
    cursor = at + IMAGE_MARK.length;
  }
  return <>{nodes}</>;
};

const cellImages = (block: DocdiffBlock | undefined, row: number, col: number) => {
  if (!block?.grid) return [];
  let cursor = 0;
  for (let rowIndex = 0; rowIndex < block.grid.length; rowIndex += 1) {
    for (let colIndex = 0; colIndex < block.grid[rowIndex].length; colIndex += 1) {
      const count = block.grid[rowIndex][colIndex].split(IMAGE_MARK).length - 1;
      if (rowIndex === row && colIndex === col) {
        return (block.images || []).slice(cursor, cursor + count);
      }
      cursor += count;
    }
  }
  return [];
};

const markedSpans = (diff: DocdiffItem, side: 'old' | 'new', text: string) => {
  const spans = side === 'old' ? diff.oldSpans : diff.newSpans;
  if (spans.length) return spans;
  if (!text) return [];
  if ((side === 'old' && diff.kind === 'delete') || (side === 'new' && diff.kind === 'insert')) {
    return [[0, text.length]];
  }
  return [];
};

const DiffDetail = ({
  diff,
  index,
  total,
  oldText,
  newText,
  comparisonId,
  oldBlock,
  newBlock,
  onPrev,
  onNext,
}: {
  diff: DocdiffItem;
  index: number;
  total: number;
  oldText: string;
  newText: string;
  comparisonId: string;
  oldBlock?: DocdiffBlock;
  newBlock?: DocdiffBlock;
  onPrev: () => void;
  onNext: () => void;
}) => (
  <div className='flex flex-col gap-3'>
    <div className='flex items-center justify-between gap-2'>
      <p className='text-dns-14B-130 text-solid-gray-900'>
        {index + 1} / {total}
        <span className='ml-2'>{KIND_LABEL[diff.kind]}</span>
      </p>
      <span className='flex gap-2'>
        <Button type='button' size='xs' variant='outline' disabled={index <= 0} onClick={onPrev}>
          前へ
        </Button>
        <Button
          type='button'
          size='xs'
          variant='outline'
          disabled={index >= total - 1}
          onClick={onNext}
        >
          次へ
        </Button>
      </span>
    </div>
    {diff.location ? <p className='text-dns-14N-130 text-solid-gray-600'>{diff.location}</p> : null}
    <JudgmentNote judgment={diff.judgment} />
    {diff.kind === 'move' ? (
      <p className='text-dns-14N-130 text-solid-gray-600'>内容は同じで、位置だけ違います。</p>
    ) : null}
    {diff.cells.length ? (
      <ul className='flex flex-col gap-2'>
        {diff.cells.map((cell) => (
          <li key={`${cell.row}-${cell.col}`} className='text-sm leading-6'>
            <p className='text-dns-14B-130'>
              {cell.row + 1}行 {cell.col + 1}列
            </p>
            <p className='mt-1 text-solid-gray-600'>旧</p>
            <div className='bg-rose-100 underline decoration-rose-700 decoration-2'>
              {cell.old ? (
                <MarkedText
                  text={cell.old}
                  images={cellImages(oldBlock, cell.row, cell.col)}
                  comparisonId={comparisonId}
                  side='old'
                  spans={[[0, cell.old.length]]}
                  tone='old'
                />
              ) : (
                '（空）'
              )}
            </div>
            <p className='mt-1 text-solid-gray-600'>新</p>
            <div className='bg-emerald-100 underline decoration-emerald-700 decoration-2'>
              {cell.new ? (
                <MarkedText
                  text={cell.new}
                  images={cellImages(newBlock, cell.row, cell.col)}
                  comparisonId={comparisonId}
                  side='new'
                  spans={[[0, cell.new.length]]}
                  tone='new'
                />
              ) : (
                '（空）'
              )}
            </div>
          </li>
        ))}
      </ul>
    ) : (
      <div className='grid gap-3 md:grid-cols-2'>
        <div>
          <p className='text-dns-14B-130 text-solid-gray-700'>旧</p>
          <div className='mt-1 whitespace-pre-wrap break-words text-sm leading-6'>
            {oldText ? (
              <MarkedText
                text={oldText}
                images={oldBlock?.images || []}
                comparisonId={comparisonId}
                side='old'
                spans={markedSpans(diff, 'old', oldText)}
                tone='old'
              />
            ) : (
              <span className='text-solid-gray-500'>旧版にはありません。</span>
            )}
          </div>
        </div>
        <div>
          <p className='text-dns-14B-130 text-solid-gray-700'>新</p>
          <div className='mt-1 whitespace-pre-wrap break-words text-sm leading-6'>
            {newText ? (
              <MarkedText
                text={newText}
                images={newBlock?.images || []}
                comparisonId={comparisonId}
                side='new'
                spans={markedSpans(diff, 'new', newText)}
                tone='new'
              />
            ) : (
              <span className='text-solid-gray-500'>新版にはありません。</span>
            )}
          </div>
        </div>
      </div>
    )}
  </div>
);

const scrollBlockInto = (scrollerId: string, blockId: string) => {
  const root = document.getElementById(scrollerId);
  const node = document.getElementById(`docdiff-${blockId}`);
  if (!root || !node) return;
  const top = node.getBoundingClientRect().top - root.getBoundingClientRect().top + root.scrollTop;
  root.scrollTo({ top: Math.max(0, top - 8), behavior: 'smooth' });
};

type PageBox = { id: string; bbox: number[]; active: boolean; image?: boolean; diffId?: string };

const pageBoxes = (
  blocks: DocdiffBlock[] | undefined,
  page: number,
  activeIds: Set<string>,
  diffByBlock: Map<string, string>,
): PageBox[] =>
  (blocks || []).flatMap((block): PageBox[] => {
    if (block.page !== page || !block.bbox) return [];
    if (activeIds.has(block.id)) {
      return [{ id: block.id, bbox: block.bbox, active: true, diffId: diffByBlock.get(block.id) }];
    }
    if (block.text === IMAGE_MARK) {
      return [{ id: block.id, bbox: block.bbox, active: false, image: true }];
    }
    return [];
  });

const PageSheet = ({
  comparisonId,
  side,
  page,
  boxes,
  onOpen,
}: {
  comparisonId: string;
  side: 'old' | 'new';
  page: number;
  boxes: PageBox[];
  onOpen: (diffId: string, node: HTMLElement) => void;
}) => {
  const [url, setUrl] = useState('');
  useEffect(() => {
    let cancelled = false;
    let objectUrl = '';
    void teamApi
      .getBlob(`docdiff/comparisons/${comparisonId}/pages/${side}/${page}`)
      .then(({ blob }) => {
        if (cancelled) return;
        objectUrl = URL.createObjectURL(blob);
        setUrl(objectUrl);
      })
      .catch(() => {
        if (!cancelled) setUrl('');
      });
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [comparisonId, side, page]);
  return (
    <article
      id={`docdiff-sheet-${side}-${page}`}
      data-page={page}
      className='relative mb-3 border border-solid-gray-300 bg-white'
    >
      {url ? (
        <img src={url} alt={`${page}ページ`} className='w-full' />
      ) : (
        <p className='p-4 text-sm'>ページを読み込んでいます。</p>
      )}
      {boxes.map((box) =>
        box.active && box.diffId ? (
          <button
            key={box.id}
            id={`docdiff-mark-${side}-${box.id}`}
            type='button'
            aria-label='この差分を表示'
            className='absolute cursor-pointer border-2 border-amber-700 bg-amber-300/30'
            style={{
              left: `${box.bbox[0] * 100}%`,
              top: `${box.bbox[1] * 100}%`,
              width: `${(box.bbox[2] - box.bbox[0]) * 100}%`,
              height: `${(box.bbox[3] - box.bbox[1]) * 100}%`,
            }}
            onClick={(event) => onOpen(box.diffId || '', event.currentTarget)}
          />
        ) : (
          <span
            key={box.id}
            className={
              box.image
                ? 'pointer-events-none absolute border-2 border-sky-700/80 bg-sky-200/25'
                : 'pointer-events-none absolute border border-amber-600/70'
            }
            style={{
              left: `${box.bbox[0] * 100}%`,
              top: `${box.bbox[1] * 100}%`,
              width: `${(box.bbox[2] - box.bbox[0]) * 100}%`,
              height: `${(box.bbox[3] - box.bbox[1]) * 100}%`,
            }}
          />
        ),
      )}
    </article>
  );
};

const PageStep = ({
  label,
  disabled,
  onClick,
  children,
}: {
  label: string;
  disabled: boolean;
  onClick: () => void;
  children: ReactNode;
}) => (
  <button
    type='button'
    aria-label={label}
    disabled={disabled}
    onClick={onClick}
    className='inline-flex w-6 items-center justify-center text-blue-900 enabled:hover:bg-blue-200 disabled:text-solid-gray-300'
  >
    {children}
  </button>
);

const PagePager = ({
  page,
  pageCount,
  onPage,
}: {
  page: number;
  pageCount: number;
  onPage: (page: number) => void;
}) => {
  const go = (next: number) => onPage(Math.min(pageCount, Math.max(1, next)));
  const atStart = page <= 1;
  const atEnd = page >= pageCount;
  return (
    <span className='inline-flex h-7 shrink-0 items-stretch divide-x divide-solid-gray-420 overflow-hidden rounded-4 border border-solid-gray-420 bg-white'>
      <PageStep label='先頭へ' disabled={atStart} onClick={() => go(1)}>
        <PiCaretLineLeft size={16} />
      </PageStep>
      <PageStep label='10ページ戻る' disabled={atStart} onClick={() => go(page - 10)}>
        <PiCaretDoubleLeft size={16} />
      </PageStep>
      <PageStep label='前のページ' disabled={atStart} onClick={() => go(page - 1)}>
        <PiCaretLeft size={16} />
      </PageStep>
      <span className='flex min-w-12 items-center justify-center px-1.5 text-dns-14N-130 text-solid-gray-800'>
        {page}/{pageCount}
      </span>
      <PageStep label='次のページ' disabled={atEnd} onClick={() => go(page + 1)}>
        <PiCaretRight size={16} />
      </PageStep>
      <PageStep label='10ページ進む' disabled={atEnd} onClick={() => go(page + 10)}>
        <PiCaretDoubleRight size={16} />
      </PageStep>
      <PageStep label='末尾へ' disabled={atEnd} onClick={() => go(pageCount)}>
        <PiCaretLineRight size={16} />
      </PageStep>
    </span>
  );
};

const PAGE_SCALES = [50, 75, 100, 125, 150, 200];

const ScaleControl = ({
  scale,
  onScale,
}: {
  scale: number;
  onScale: (scale: number) => void;
}) => {
  const index = PAGE_SCALES.indexOf(scale);
  const smaller = PAGE_SCALES[Math.max(0, index - 1)] ?? scale;
  const larger = PAGE_SCALES[Math.min(PAGE_SCALES.length - 1, index + 1)] ?? scale;
  return (
    <span className='inline-flex h-7 items-stretch divide-x divide-solid-gray-420 overflow-hidden rounded-4 border border-solid-gray-420 bg-white shadow-md'>
      <PageStep label='縮小' disabled={index <= 0} onClick={() => onScale(smaller)}>
        −
      </PageStep>
      <button
        type='button'
        aria-label='100%に戻す'
        className='min-w-12 px-1.5 text-dns-14N-130 text-solid-gray-800 enabled:hover:bg-blue-200'
        onClick={() => onScale(100)}
      >
        {scale}%
      </button>
      <PageStep
        label='拡大'
        disabled={index < 0 || index >= PAGE_SCALES.length - 1}
        onClick={() => onScale(larger)}
      >
        +
      </PageStep>
    </span>
  );
};

const PageColumn = ({
  title,
  comparisonId,
  side,
  page,
  pageCount,
  jump,
  focusBlockId,
  blocks,
  activeIds,
  diffByBlock,
  onOpen,
  onPage,
  onVisible,
  fallback,
}: {
  title: string;
  comparisonId: string;
  side: 'old' | 'new';
  page: number;
  pageCount: number;
  jump: number;
  focusBlockId: string | null;
  blocks: DocdiffBlock[];
  activeIds: Set<string>;
  diffByBlock: Map<string, string>;
  onOpen: (diffId: string, node: HTMLElement) => void;
  onPage: (page: number) => void;
  onVisible: (page: number) => void;
  fallback: ReactNode;
}) => {
  const scroller = useRef<HTMLDivElement>(null);
  const onVisibleRef = useRef(onVisible);
  const suspendVisible = useRef(false);
  const scaleAnchor = useRef<{ x: number; y: number } | null>(null);
  const [scale, setScale] = useState(100);
  onVisibleRef.current = onVisible;
  const changeScale = (next: number) => {
    const root = scroller.current;
    if (!root || next === scale) return;
    scaleAnchor.current = {
      x: (root.scrollLeft + root.clientWidth / 2) / scale,
      y: (root.scrollTop + root.clientHeight / 2) / scale,
    };
    setScale(next);
  };
  useLayoutEffect(() => {
    const root = scroller.current;
    const anchor = scaleAnchor.current;
    if (!root || !anchor) return;
    root.scrollLeft = Math.max(0, anchor.x * scale - root.clientWidth / 2);
    root.scrollTop = Math.max(0, anchor.y * scale - root.clientHeight / 2);
    scaleAnchor.current = null;
  }, [scale]);
  useEffect(() => {
    if (!jump || pageCount < 1) return;
    const root = scroller.current;
    const sheet = document.getElementById(`docdiff-sheet-${side}-${page}`);
    if (!root || !sheet) return;
    const mark = focusBlockId
      ? document.getElementById(`docdiff-mark-${side}-${focusBlockId}`)
      : null;
    const target = mark && sheet.contains(mark) ? mark : sheet;
    suspendVisible.current = true;
    const align = () => {
      const targetBox = target.getBoundingClientRect();
      const rootBox = root.getBoundingClientRect();
      const top = targetBox.top - rootBox.top + root.scrollTop;
      const left = targetBox.left - rootBox.left + root.scrollLeft;
      root.scrollTo({
        top: Math.max(0, top - root.clientHeight / 2 + targetBox.height / 2),
        left: Math.max(0, left - root.clientWidth / 2 + targetBox.width / 2),
        behavior: 'auto',
      });
    };
    align();
    const again = window.setTimeout(align, 200);
    const release = window.setTimeout(() => {
      suspendVisible.current = false;
    }, 400);
    return () => {
      window.clearTimeout(again);
      window.clearTimeout(release);
      suspendVisible.current = false;
    };
  }, [focusBlockId, jump, pageCount, side]);
  useEffect(() => {
    const root = scroller.current;
    if (!root || pageCount < 1) return;
    const observer = new IntersectionObserver(
      (entries) => {
        if (suspendVisible.current) return;
        const best = entries
          .filter((entry) => entry.isIntersecting)
          .sort((left, right) => right.intersectionRatio - left.intersectionRatio)[0];
        if (!best) return;
        const next = Number((best.target as HTMLElement).dataset.page);
        if (next) onVisibleRef.current(next);
      },
      { root, threshold: [0.55] },
    );
    for (const node of root.querySelectorAll('[data-page]')) observer.observe(node);
    return () => observer.disconnect();
  }, [comparisonId, pageCount, side]);
  return (
    <section
      id={`docdiff-column-${side}`}
      className='relative flex min-h-0 min-w-0 flex-col overflow-hidden rounded-8 border border-solid-gray-300'
    >
      <div className='flex shrink-0 items-center justify-between gap-2 border-b border-solid-gray-300 px-3 py-2'>
        <h3 className='min-w-0 truncate text-dns-14B-130'>{title}</h3>
        {pageCount > 0 ? <PagePager page={page} pageCount={pageCount} onPage={onPage} /> : null}
      </div>
      <div
        id={`docdiff-scroll-${side}`}
        ref={scroller}
        className='min-h-0 flex-1 overflow-auto bg-solid-gray-100 p-3'
      >
        <div className='mx-auto' style={{ width: `${scale}%` }}>
          {pageCount > 0
            ? Array.from({ length: pageCount }, (_, index) => index + 1).map((number) => (
                <PageSheet
                  key={number}
                  comparisonId={comparisonId}
                  side={side}
                  page={number}
                  boxes={pageBoxes(blocks, number, activeIds, diffByBlock)}
                  onOpen={onOpen}
                />
              ))
            : fallback}
        </div>
      </div>
      <div className='absolute right-4 bottom-3 z-10'>
        <ScaleControl scale={scale} onScale={changeScale} />
      </div>
    </section>
  );
};

const WordPane = ({
  blocks,
  selected,
  focusIds,
  changed,
  comparisonId,
  side,
  onOpen,
}: {
  blocks: DocdiffBlock[];
  selected: DocdiffItem | null;
  focusIds: Set<string>;
  changed: Set<string>;
  comparisonId: string;
  side: 'old' | 'new';
  onOpen: (blockId: string, node: HTMLElement) => void;
}) => {
  if (!blocks.length) {
    return <p className='p-3 text-sm text-solid-gray-600'>表示する文はありません。</p>;
  }
  return (
    <div className='flex flex-col gap-3 overflow-auto p-3 text-sm leading-6'>
      {blocks.map((block) => {
        const active = focusIds.has(block.id);
        const spans =
          selected?.oldId === block.id
            ? selected.oldSpans
            : selected?.newId === block.id
              ? selected.newSpans
              : [];
        const tone = selected?.oldId === block.id ? 'old' : 'new';
        let imageCursor = 0;
        return (
          <div
            key={block.id}
            id={`docdiff-${block.id}`}
            className={
              active
                ? 'cursor-pointer rounded-md bg-amber-50 p-2 ring-1 ring-amber-600'
                : changed.has(block.id)
                  ? 'rounded-md bg-solid-gray-50 p-2'
                  : 'p-2'
            }
            onClick={(event) => {
              if (!active) return;
              onOpen(block.id, event.currentTarget);
            }}
            onKeyDown={(event) => {
              if (!active || (event.key !== 'Enter' && event.key !== ' ')) return;
              event.preventDefault();
              onOpen(block.id, event.currentTarget);
            }}
            role={active ? 'button' : undefined}
            tabIndex={active ? 0 : undefined}
          >
            {block.kind === 'table' && block.grid ? (
              <table className='w-full border-collapse text-left'>
                <tbody>
                  {block.grid.map((row, rowIndex) => (
                    <tr key={rowIndex}>
                      {row.map((cell, colIndex) => {
                        const count = cell.split(IMAGE_MARK).length - 1;
                        const ids = (block.images || []).slice(imageCursor, imageCursor + count);
                        imageCursor += count;
                        return (
                          <td key={colIndex} className='border border-solid-gray-300 px-2 py-1'>
                            <MarkedText
                              text={cell}
                              images={ids}
                              comparisonId={comparisonId}
                              side={side}
                              spans={[]}
                              tone={tone}
                            />
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <p className={block.kind === 'heading' ? 'font-bold' : ''}>
                <MarkedText
                  text={block.text}
                  images={block.images || []}
                  comparisonId={comparisonId}
                  side={side}
                  spans={spans}
                  tone={tone}
                />
              </p>
            )}
            {block.warning ? <p className='mt-1 text-xs text-amber-800'>{block.warning}</p> : null}
          </div>
        );
      })}
    </div>
  );
};

type CalloutAnchor = {
  side: 'old' | 'new';
  left: number;
  top: number;
  width: number;
  height: number;
};

const DiffCallout = ({
  anchor,
  onClose,
  children,
}: {
  anchor: CalloutAnchor;
  onClose: () => void;
  children: ReactNode;
}) => {
  const panelRef = useRef<HTMLDivElement>(null);
  const [frame, setFrame] = useState({ left: 16, top: 96, width: 360 });
  const [panelBox, setPanelBox] = useState<DOMRect | null>(null);
  const opposite = anchor.side === 'old' ? 'new' : 'old';

  useLayoutEffect(() => {
    const place = () => {
      const host = document.getElementById(`docdiff-scroll-${opposite}`);
      if (!host) return;
      const rect = host.getBoundingClientRect();
      const next = {
        left: rect.left + 8,
        top: rect.top + 8,
        width: Math.max(180, rect.width - 16),
      };
      setFrame((current) =>
        current.left === next.left && current.top === next.top && current.width === next.width
          ? current
          : next,
      );
    };
    place();
    window.addEventListener('resize', place);
    return () => window.removeEventListener('resize', place);
  }, [opposite]);

  useLayoutEffect(() => {
    const node = panelRef.current;
    if (!node) return;
    const measure = () => {
      const next = node.getBoundingClientRect();
      setPanelBox((current) => {
        if (
          current &&
          Math.abs(current.left - next.left) < 1 &&
          Math.abs(current.top - next.top) < 1 &&
          Math.abs(current.width - next.width) < 1 &&
          Math.abs(current.height - next.height) < 1
        ) {
          return current;
        }
        return next;
      });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(node);
    return () => observer.disconnect();
  }, [frame.left, frame.top, frame.width]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const clickedHost = document
    .getElementById(`docdiff-scroll-${anchor.side}`)
    ?.getBoundingClientRect();
  const oppositeHost = document
    .getElementById(`docdiff-scroll-${opposite}`)
    ?.getBoundingClientRect();
  const anchorY = anchor.top + anchor.height / 2;
  let startX = anchor.left + anchor.width / 2;
  let startY = anchorY;
  let path = '';
  if (panelBox && clickedHost && oppositeHost) {
    const panelY = Math.min(panelBox.bottom - 20, Math.max(panelBox.top + 28, anchorY));
    const sideBySide = Math.abs(clickedHost.top - oppositeHost.top) < 40;
    if (sideBySide) {
      const fromLeft = anchor.side === 'old';
      startX = fromLeft ? anchor.left + anchor.width : anchor.left;
      startY = anchorY;
      const endX = fromLeft ? panelBox.left : panelBox.right;
      const gutter = fromLeft
        ? (clickedHost.right + oppositeHost.left) / 2
        : (oppositeHost.right + clickedHost.left) / 2;
      path =
        `M ${startX} ${startY} L ${gutter} ${startY} ` +
        `L ${gutter} ${panelY} L ${endX} ${panelY}`;
    } else {
      startX = anchor.left + anchor.width / 2;
      startY = anchorY;
      const endX = startX < panelBox.left ? panelBox.left : panelBox.right;
      path = `M ${startX} ${startY} L ${startX} ${panelY} L ${endX} ${panelY}`;
    }
  }

  return createPortal(
    <>
      <svg className='pointer-events-none fixed inset-0 z-40 h-full w-full' aria-hidden='true'>
        {path ? (
          <>
            <path
              d={path}
              fill='none'
              stroke='white'
              strokeWidth='5'
              strokeLinejoin='round'
              strokeLinecap='round'
            />
            <path
              d={path}
              fill='none'
              stroke='#b45309'
              strokeWidth='2'
              strokeLinejoin='round'
              strokeLinecap='round'
            />
            <circle cx={startX} cy={startY} r='4' fill='#b45309' />
          </>
        ) : null}
      </svg>
      <div
        ref={panelRef}
        role='dialog'
        aria-label='差分'
        className='fixed z-40 flex max-h-[min(20rem,42vh)] flex-col overflow-hidden rounded-8 border-2 border-amber-700 bg-white p-4 shadow-xl'
        style={{ left: frame.left, top: frame.top, width: frame.width }}
      >
        <div className='flex shrink-0 items-center justify-between gap-2 border-b border-solid-gray-300 pb-2'>
          <h2 className='text-std-18B-160 text-solid-gray-900'>差分</h2>
          <Button type='button' size='xs' variant='outline' onClick={onClose}>
            閉じる
          </Button>
        </div>
        <div className='mt-3 min-h-0 overflow-y-auto'>{children}</div>
      </div>
    </>,
    document.body,
  );
};

export const DocdiffPage = () => {
  const [restoreId] = useState(() => readView().id);
  const { config, isLoading, unavailable } = useDocdiffConfig();
  const enabled = config?.enabled === true;
  const { items, mutate } = useDocdiffList(enabled);
  const actions = useDocdiffActions();
  const [judging, setJudging] = useState(false);
  const [judgeOff, setJudgeOff] = useState(false);
  const judgingRef = useRef(false);
  const { documentTitle, howToUse, title, description } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    DOC_DIFF_EXAPP_ID,
    '文書比較',
    '新旧の文書を並べ、見出し・段落・表などの差分を確認します。',
    enabled || !isLoading,
  );
  const [pane, setPane] = useState<DocdiffPane>(() => readView().pane);
  const [helpOpen, setHelpOpen] = useState(false);
  const [newName, setNewName] = useState('');
  const [listTitles, setListTitles] = useState<Record<string, string>>({});
  const [oldFile, setOldFile] = useState<File | null>(null);
  const [newFile, setNewFile] = useState<File | null>(null);
  const [draft, setDraft] = useState<DocdiffOptions>(defaultOptions);
  const [result, setResult] = useState<DocdiffResult | null>(null);
  const [selectedId, setSelectedId] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const [callout, setCallout] = useState<CalloutAnchor | null>(null);
  const calloutSideRef = useRef<'old' | 'new' | null>(null);
  calloutSideRef.current = callout?.side ?? null;
  const [oldVersion, setOldVersion] = useState('');
  const [newVersion, setNewVersion] = useState('');
  const [revisedOn, setRevisedOn] = useState(todayText);
  const [oldPage, setOldPage] = useState(1);
  const [newPage, setNewPage] = useState(1);
  const [oldJump, setOldJump] = useState(0);
  const [newJump, setNewJump] = useState(0);
  const [oldFocusId, setOldFocusId] = useState<string | null>(null);
  const [newFocusId, setNewFocusId] = useState<string | null>(null);

  const pendingJudgments = (result?.diffs || []).filter((diff) => !diff.judgment).length;

  const visibleDiffs = useMemo(() => result?.diffs || [], [result]);
  const selected = visibleDiffs.find((diff) => diff.id === selectedId) || visibleDiffs[0] || null;
  const diffByBlock = useMemo(() => {
    const map = new Map<string, string>();
    for (const diff of visibleDiffs) {
      if (diff.oldId) map.set(diff.oldId, diff.id);
      if (diff.newId) map.set(diff.newId, diff.id);
    }
    return map;
  }, [visibleDiffs]);
  const openDiff = (diffId: string, side: 'old' | 'new', node: HTMLElement) => {
    if (!diffId) return;
    const rect = node.getBoundingClientRect();
    setSelectedId(diffId);
    setCallout({
      side,
      left: rect.left,
      top: rect.top,
      width: rect.width,
      height: rect.height,
    });
    setDetailOpen(true);
  };
  const closeDiff = () => setDetailOpen(false);
  const focusIds = useMemo(() => {
    const ids = new Set<string>();
    if (!selected) return ids;
    const mates = selected.judgment?.group
      ? visibleDiffs.filter((diff) => diff.judgment?.group === selected.judgment?.group)
      : [selected];
    for (const diff of mates) {
      if (diff.oldId) ids.add(diff.oldId);
      if (diff.newId) ids.add(diff.newId);
    }
    return ids;
  }, [selected, visibleDiffs]);
  const oldBlocks = useMemo(() => blockMap(result?.oldBlocks || []), [result]);
  const newBlocks = useMemo(() => blockMap(result?.newBlocks || []), [result]);
  const changed = useMemo(() => {
    const ids = new Set<string>();
    for (const diff of visibleDiffs) {
      if (diff.oldId) ids.add(diff.oldId);
      if (diff.newId) ids.add(diff.newId);
    }
    return ids;
  }, [visibleDiffs]);

  useEffect(() => {
    setJudgeOff(false);
    setOldVersion(result?.release?.oldVersion || '');
    setNewVersion(result?.release?.newVersion || '');
    setRevisedOn(result?.release?.revisedOn || todayText());
  }, [result?.id]);

  const persistRelease = async (decisions: { id: string; adopted: boolean }[] = []) => {
    if (!result?.compared) return null;
    const next = await actions.saveRelease(result.id, {
      oldVersion,
      newVersion,
      revisedOn,
      decisions,
    });
    if (next) setResult(next);
    return next;
  };

  useEffect(() => {
    if (
      !result?.compared ||
      !result.id ||
      judgeOff ||
      pendingJudgments === 0 ||
      judgingRef.current
    ) {
      return;
    }
    const id = result.id;
    judgingRef.current = true;
    setJudging(true);
    void actions
      .judge(id)
      .then((next) => {
        if (!next || next.judge?.enabled === false) setJudgeOff(true);
        if (next && next.id === id) setResult(next);
      })
      .finally(() => {
        judgingRef.current = false;
        setJudging(false);
      });
  }, [actions.judge, judgeOff, pendingJudgments, result?.compared, result?.id]);

  useEffect(() => {
    if (!selected) return;
    const mates = selected.judgment?.group
      ? visibleDiffs.filter((diff) => diff.judgment?.group === selected.judgment?.group)
      : [selected];
    const oldTargets = mates
      .map((diff) => (diff.oldId ? oldBlocks.get(diff.oldId) : undefined))
      .filter((block): block is DocdiffBlock => Boolean(block));
    const newTargets = mates
      .map((diff) => (diff.newId ? newBlocks.get(diff.newId) : undefined))
      .filter((block): block is DocdiffBlock => Boolean(block));
    const oldOwn = selected.oldId ? oldBlocks.get(selected.oldId) : undefined;
    const newOwn = selected.newId ? newBlocks.get(selected.newId) : undefined;
    const oldPlaced = oldOwn?.page ? oldOwn : oldTargets.find((block) => block.page);
    const newPlaced = newOwn?.page ? newOwn : newTargets.find((block) => block.page);
    if (oldPlaced?.page) {
      setOldFocusId(oldPlaced.id);
      setOldPage(oldPlaced.page);
      setOldJump((current) => current + 1);
    } else if (oldTargets[0]) {
      scrollBlockInto('docdiff-scroll-old', oldTargets[0].id);
    }
    if (newPlaced?.page) {
      setNewFocusId(newPlaced.id);
      setNewPage(newPlaced.page);
      setNewJump((current) => current + 1);
    } else if (newTargets[0]) {
      scrollBlockInto('docdiff-scroll-new', newTargets[0].id);
    }
    const item = document.getElementById(`docdiff-item-${selected.id}`);
    const list = item?.closest('ul');
    if (item && list) {
      const left =
        item.getBoundingClientRect().left - list.getBoundingClientRect().left + list.scrollLeft;
      list.scrollTo({ left: Math.max(0, left - 8), behavior: 'smooth' });
    }
  }, [selected, oldBlocks, newBlocks, visibleDiffs]);

  useEffect(() => {
    if (!detailOpen || !selected) return;
    const read = () => {
      const preferred = calloutSideRef.current;
      if (!preferred) return;
      const ownId = preferred === 'old' ? selected.oldId : selected.newId;
      const otherSide = preferred === 'old' ? 'new' : 'old';
      const otherId = otherSide === 'old' ? selected.oldId : selected.newId;
      const side = ownId ? preferred : otherId ? otherSide : preferred;
      const blockId = ownId || otherId;
      if (!blockId) return;
      const node =
        document.getElementById(`docdiff-mark-${side}-${blockId}`) ||
        document.getElementById(`docdiff-${blockId}`);
      if (!node) return;
      const rect = node.getBoundingClientRect();
      setCallout((current) => {
        if (!current) return current;
        if (
          current.side === side &&
          Math.abs(current.left - rect.left) < 1 &&
          Math.abs(current.top - rect.top) < 1 &&
          Math.abs(current.width - rect.width) < 1 &&
          Math.abs(current.height - rect.height) < 1
        ) {
          return current;
        }
        return { side, left: rect.left, top: rect.top, width: rect.width, height: rect.height };
      });
    };
    read();
    const oldRoot = document.getElementById('docdiff-scroll-old');
    const newRoot = document.getElementById('docdiff-scroll-new');
    oldRoot?.addEventListener('scroll', read, { passive: true });
    newRoot?.addEventListener('scroll', read, { passive: true });
    window.addEventListener('resize', read);
    const later = window.setTimeout(read, 80);
    const again = window.setTimeout(read, 240);
    return () => {
      oldRoot?.removeEventListener('scroll', read);
      newRoot?.removeEventListener('scroll', read);
      window.removeEventListener('resize', read);
      window.clearTimeout(later);
      window.clearTimeout(again);
    };
  }, [detailOpen, selected]);

  useEffect(() => {
    const root = document.getElementById('layoutRoot');
    const main = document.getElementById('mainContents');
    const column = main?.parentElement ?? null;
    const row = column?.parentElement ?? null;
    const html = document.documentElement;
    const prevHtmlOverflow = html.style.overflow;
    const prevRootHeight = root?.style.height ?? '';
    const prevRootOverflow = root?.style.overflow ?? '';
    html.style.overflow = 'hidden';
    if (root) {
      root.style.height = '100dvh';
      root.style.overflow = 'hidden';
    }
    const added: Array<[HTMLElement, string[]]> = [];
    const add = (el: HTMLElement | null, classes: string[]) => {
      if (!el) return;
      const next = classes.filter((name) => !el.classList.contains(name));
      if (next.length === 0) return;
      el.classList.add(...next);
      added.push([el, next]);
    };
    add(row, ['min-h-0']);
    add(column, ['min-h-0', 'overflow-hidden']);
    add(main, ['flex', 'min-h-0', 'flex-col', 'overflow-hidden']);
    let node = document.getElementById('docdiff-shell')?.parentElement ?? null;
    while (node && node !== main) {
      add(node, ['flex', 'min-h-0', 'h-full', 'flex-1', 'flex-col', 'overflow-hidden']);
      node = node.parentElement;
    }
    return () => {
      html.style.overflow = prevHtmlOverflow;
      if (root) {
        root.style.height = prevRootHeight;
        root.style.overflow = prevRootOverflow;
      }
      for (const [el, classes] of added) {
        el.classList.remove(...classes);
      }
    };
  }, []);

  const [activeId, setActiveId] = useState<string | null>(restoreId);
  const resultRef = useRef(result);
  resultRef.current = result;

  const showResult = (next: DocdiffResult) => {
    setResult(next);
    setActiveId(next.id);
    setDraft(next.options ?? defaultOptions);
    setOldPage(1);
    setNewPage(1);
    setSelectedId(
      (next.diffs || []).find((diff) => diff.kind !== 'move')?.id || next.diffs?.[0]?.id || '',
    );
  };

  useEffect(() => {
    sessionStorage.setItem(VIEW_KEY, JSON.stringify({ id: activeId, pane }));
  }, [pane, activeId]);

  useEffect(() => {
    if (!enabled || !restoreId) return;
    let cancelled = false;
    void actions.open(restoreId).then((opened) => {
      if (!cancelled && opened && !resultRef.current) showResult(opened);
    });
    return () => {
      cancelled = true;
    };
    // 保存していた案件は最初の一度だけ開く。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, restoreId]);

  const onCreate = async () => {
    const name = newName.trim();
    if (!name || actions.busy) return;
    const created = await actions.createCase(name);
    if (!created) return;
    setNewName('');
    setOldFile(null);
    setNewFile(null);
    showResult(created);
    setPane('compare');
    await mutate();
  };

  const onSaveTitle = async (id: string) => {
    const nextTitle = (listTitles[id] ?? '').trim() || '無題';
    const current = items.find((item) => item.id === id);
    if (!current || nextTitle === current.title) return;
    const updated = await actions.rename(id, nextTitle);
    if (!updated) return;
    setListTitles((prev) => {
      const next = { ...prev };
      delete next[id];
      return next;
    });
    if (result?.id === id) setResult((prev) => (prev ? { ...prev, title: updated.title } : prev));
    await mutate();
  };

  const onRun = async () => {
    if (!result || actions.busy) return;
    if (oldFile && newFile) {
      const next = await actions.run(result.id, oldFile, newFile, draft);
      if (!next) return;
      showResult(next);
      setOldFile(null);
      setNewFile(null);
      setPane('result');
      await mutate();
      return;
    }
    if (!result.compared) return;
    const next = await actions.rerun(result.id, draft);
    if (!next) return;
    showResult(next);
    setPane('result');
    await mutate();
  };

  const onOpen = async (id: string) => {
    const opened = await actions.open(id);
    if (!opened) return;
    setOldFile(null);
    setNewFile(null);
    showResult(opened);
    setPane('compare');
  };

  const onDelete = async (id: string) => {
    const removed = await actions.remove(id);
    if (!removed) return;
    if (result?.id === id) {
      setResult(null);
      setActiveId(null);
      setPane('list');
    }
    await mutate();
  };

  const counts = result?.counts;
  const total = diffTotal(counts);
  const label = result?.title || '';
  const canRun = Boolean((oldFile && newFile) || result?.compared);
  const crumbs =
    pane !== 'list' && result
      ? [{ label: 'ホーム', to: '/' }, { label: title, onClick: () => setPane('list') }, { label }]
      : [{ label: 'ホーム', to: '/' }, { label: title }];

  return (
    <LayoutBody>
      <PageTitle title={documentTitle} />
      <div
        id='docdiff-shell'
        className='mx-auto flex min-h-0 w-full max-w-(--page-width) flex-1 flex-col overflow-hidden px-4 py-2 lg:px-6'
      >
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
            <p>文書比較は止まっています。</p>
            <p>{config?.error}</p>
            <pre className='mt-2 overflow-auto bg-solid-gray-50 p-3 text-dns-14N-130'>
              docker compose --profile docdiff up -d{'\n'}# または .env に COMPOSE_PROFILES=docdiff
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
              {result?.compared ? (
                <p className='shrink-0 pb-2 text-dns-14N-130 text-solid-gray-600'>
                  差分 {total} 件（変更 {counts?.change ?? 0}、追加 {counts?.insert ?? 0}、削除{' '}
                  {counts?.delete ?? 0}、移動 {counts?.move ?? 0}）
                  {judging ? '　差異を読んでいます。' : ''}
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
                  <h2 className='text-std-18B-160 text-solid-gray-900'>比較一覧</h2>
                  <div className='flex flex-wrap items-end gap-2'>
                    <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                      新規案件名
                      <Input
                        id='docdiff-new-name'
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
                      onClick={() => {
                        if (!newName.trim() || actions.busy) return;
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
                        <th className='px-3 py-2'>作成</th>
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
                                id={`docdiff-title-${item.id}`}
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
                            <td className='px-3 py-2 text-solid-gray-600'>
                              {item.compared ? `差分 ${diffTotal(item.counts)} 件` : '未比較'}
                            </td>
                            <td className='px-3 py-2 text-solid-gray-600'>
                              {formatWhen(item.createdAt)}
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

            {pane !== 'list' && !result ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                「比較一覧」タブから案件を開いてください。
              </div>
            ) : null}

            {pane === 'compare' && result ? (
              <section className='flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto py-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>{label}</h2>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  旧版と新版を選んで比較します。Word（.docx）と文字入り PDF
                  は、左右どちらでも選べます。一度登録したファイルは、この案件に残ります。
                </p>
                <div className='grid gap-4 md:grid-cols-2'>
                  <FilePick
                    label='旧版'
                    filename={oldFile?.name || ''}
                    registered={result.compared ? result.oldName : ''}
                    disabled={actions.busy}
                    onFile={setOldFile}
                    onDownload={() => void actions.downloadFile(result.id, 'old', result.oldName)}
                  />
                  <FilePick
                    label='新版'
                    filename={newFile?.name || ''}
                    registered={result.compared ? result.newName : ''}
                    disabled={actions.busy}
                    onFile={setNewFile}
                    onDownload={() => void actions.downloadFile(result.id, 'new', result.newName)}
                  />
                </div>
                <OptionSwitches options={draft} disabled={actions.busy} onChange={setDraft} />
                <div>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    aria-disabled={!canRun || actions.busy || undefined}
                    onClick={() => {
                      if (!canRun || actions.busy) return;
                      void onRun();
                    }}
                  >
                    {actions.busy ? '比較しています' : '比較する'}
                  </Button>
                </div>
              </section>
            ) : null}

            {pane === 'result' && result && !result.compared ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                「比較」タブで旧版と新版を選んで比較してください。
              </div>
            ) : null}

            {pane === 'result' && result?.compared ? (
              <section className='flex min-h-0 flex-1 flex-col overflow-hidden pt-2'>
                {(result.warnings || []).map((warning) => (
                  <p key={warning} className='shrink-0 pb-2 text-dns-14N-130 text-amber-800'>
                    {warning}
                  </p>
                ))}
                <div className='grid min-h-0 flex-1 gap-3 lg:grid-cols-2'>
                  <PageColumn
                    title={`旧版 ${result.oldName}`}
                    comparisonId={result.id}
                    side='old'
                    page={oldPage}
                    pageCount={result.oldPageCount}
                    jump={oldJump}
                    focusBlockId={oldFocusId}
                    blocks={result.oldBlocks}
                    activeIds={focusIds}
                    diffByBlock={diffByBlock}
                    onOpen={(diffId, node) => openDiff(diffId, 'old', node)}
                    onVisible={(next) => setOldPage((current) => (current === next ? current : next))}
                    onPage={(next) => {
                      setOldPage(next);
                      setOldJump((current) => current + 1);
                    }}
                    fallback={
                      <WordPane
                        blocks={result.oldBlocks}
                        selected={selected}
                        focusIds={focusIds}
                        changed={changed}
                        comparisonId={result.id}
                        side='old'
                        onOpen={(blockId, node) =>
                          openDiff(diffByBlock.get(blockId) || '', 'old', node)
                        }
                      />
                    }
                  />
                  <PageColumn
                    title={`新版 ${result.newName}`}
                    comparisonId={result.id}
                    side='new'
                    page={newPage}
                    pageCount={result.newPageCount}
                    jump={newJump}
                    focusBlockId={newFocusId}
                    blocks={result.newBlocks}
                    activeIds={focusIds}
                    diffByBlock={diffByBlock}
                    onOpen={(diffId, node) => openDiff(diffId, 'new', node)}
                    onVisible={(next) => setNewPage((current) => (current === next ? current : next))}
                    onPage={(next) => {
                      setNewPage(next);
                      setNewJump((current) => current + 1);
                    }}
                    fallback={
                      <WordPane
                        blocks={result.newBlocks}
                        selected={selected}
                        focusIds={focusIds}
                        changed={changed}
                        comparisonId={result.id}
                        side='new'
                        onOpen={(blockId, node) =>
                          openDiff(diffByBlock.get(blockId) || '', 'new', node)
                        }
                      />
                    }
                  />
                </div>
                <div className='mt-2 shrink-0 border-t border-solid-gray-300 bg-white'>
                  {visibleDiffs.length === 0 ? (
                    <p className='px-3 py-2 text-dns-14N-130'>差分はありません。</p>
                  ) : null}
                  <ul className='flex gap-2 overflow-x-auto px-3 py-2'>
                    {visibleDiffs.map((diff, index) => (
                      <li key={diff.id} id={`docdiff-item-${diff.id}`} className='shrink-0'>
                        <button
                          type='button'
                          className={
                            selected?.id === diff.id
                              ? 'rounded bg-amber-50 px-3 py-1 text-left text-dns-14N-130'
                              : 'rounded px-3 py-1 text-left text-dns-14N-130 hover:bg-solid-gray-50'
                          }
                          onClick={() => setSelectedId(diff.id)}
                        >
                          <span className='font-bold'>
                            {index + 1}. {KIND_LABEL[diff.kind]}
                            {diff.judgment?.label ? `（${diff.judgment.label}）` : ''}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </div>
              </section>
            ) : null}

            {pane === 'export' && result && !result.compared ? (
              <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                比較が終わってから、変更一覧を書き出せます。
              </div>
            ) : null}

            {pane === 'export' && result?.compared ? (
              <section className='flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto py-4'>
                <h2 className='text-std-18B-160 text-solid-gray-900'>出力</h2>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  残す差分を選んで、{label} の改版履歴を Excel に書き出します。
                </p>
                <div className='grid gap-3 md:grid-cols-2'>
                  <p className='text-dns-14N-130'>
                    <span className='font-bold'>旧文書</span>
                    <span className='mt-1 block break-all'>{result.oldName}</span>
                  </p>
                  <p className='text-dns-14N-130'>
                    <span className='font-bold'>新文書</span>
                    <span className='mt-1 block break-all'>{result.newName}</span>
                  </p>
                </div>
                <div className='grid gap-3 md:grid-cols-3'>
                  <label className='flex flex-col gap-1 text-dns-14N-130'>
                    旧版
                    <Input
                      blockSize='sm'
                      value={oldVersion}
                      onChange={(event) => setOldVersion(event.target.value)}
                      onBlur={() => void persistRelease()}
                    />
                  </label>
                  <label className='flex flex-col gap-1 text-dns-14N-130'>
                    新版
                    <Input
                      blockSize='sm'
                      value={newVersion}
                      onChange={(event) => setNewVersion(event.target.value)}
                      onBlur={() => void persistRelease()}
                    />
                  </label>
                  <label className='flex flex-col gap-1 text-dns-14N-130'>
                    日付
                    <Input
                      blockSize='sm'
                      type='date'
                      value={revisedOn}
                      onChange={(event) => setRevisedOn(event.target.value)}
                      onBlur={() => void persistRelease()}
                    />
                  </label>
                </div>
                <p className='text-std-16N-170'>
                  採用 {visibleDiffs.filter(adoptedOf).length} 件 / 差分 {total} 件
                </p>
                <ul className='flex flex-col gap-2'>
                  {visibleDiffs.map((diff, index) => {
                    const adopted = adoptedOf(diff);
                    const oldText = diff.oldId ? oldBlocks.get(diff.oldId)?.text || '' : '';
                    const newText = diff.newId ? newBlocks.get(diff.newId)?.text || '' : '';
                    return (
                      <li key={diff.id} className='rounded-8 border border-solid-gray-300 p-3'>
                        <label className='flex items-start gap-2 text-dns-14N-130'>
                          <input
                            type='checkbox'
                            className='mt-1'
                            checked={adopted}
                            onChange={() =>
                              void persistRelease([{ id: diff.id, adopted: !adopted }])
                            }
                          />
                          <span>
                            <span className='font-bold'>
                              {index + 1}. {KIND_LABEL[diff.kind]}
                              {diff.judgment?.label ? `（${diff.judgment.label}）` : ''}
                            </span>
                            <span className='mt-1 block text-solid-gray-700'>
                              変更前: {oldText ? clipText(oldText) : '旧版にはありません。'}
                            </span>
                            <span className='block text-solid-gray-700'>
                              変更後: {newText ? clipText(newText) : '新版にはありません。'}
                            </span>
                          </span>
                        </label>
                      </li>
                    );
                  })}
                </ul>
                {(result.warnings || []).map((warning) => (
                  <p key={warning} className='text-dns-14N-130 text-amber-800'>
                    {warning}
                  </p>
                ))}
                <div>
                  <Button
                    type='button'
                    size='sm'
                    variant='solid-fill'
                    onClick={() => {
                      void (async () => {
                        const saved = await persistRelease();
                        if (saved) await actions.download(saved.id);
                      })();
                    }}
                  >
                    改版履歴を書き出す
                  </Button>
                </div>
              </section>
            ) : null}
          </>
        ) : null}
      </div>

      {detailOpen && callout && selected ? (
        <DiffCallout anchor={callout} onClose={closeDiff}>
          <DiffDetail
            diff={selected}
            index={Math.max(
              0,
              visibleDiffs.findIndex((diff) => diff.id === selected.id),
            )}
            total={visibleDiffs.length}
            oldText={(selected.oldId && oldBlocks.get(selected.oldId)?.text) || ''}
            newText={(selected.newId && newBlocks.get(selected.newId)?.text) || ''}
            comparisonId={result?.id || ''}
            oldBlock={selected.oldId ? oldBlocks.get(selected.oldId) : undefined}
            newBlock={selected.newId ? newBlocks.get(selected.newId) : undefined}
            onPrev={() => {
              const index = visibleDiffs.findIndex((diff) => diff.id === selected.id);
              const prev = visibleDiffs[index - 1];
              if (prev) setSelectedId(prev.id);
            }}
            onNext={() => {
              const index = visibleDiffs.findIndex((diff) => diff.id === selected.id);
              const next = visibleDiffs[index + 1];
              if (next) setSelectedId(next.id);
            }}
          />
        </DiffCallout>
      ) : null}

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
                <p>・「比較一覧」で案件名を付けて作ります。名前は一覧の欄で変えられます。</p>
                <p>
                  ・「比較」で旧版と新版を選びます。Word と文字入り PDF は、左右どちらでも選べます。
                </p>
                <p>
                  ・「結果」では、左右にページを積みます。枠をクリックすると、反対側の上部に吹き出しで表示します。各画面の右下で、その画面の大きさを変えられます。
                </p>
                <p>・「出力」で残す差分を選び、改版履歴を Excel に書き出します。</p>
                <p>
                  ・有効化: <code>docker compose --profile docdiff up -d</code> または{' '}
                  <code>COMPOSE_PROFILES=docdiff</code>
                </p>
              </div>
            )}
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </LayoutBody>
  );
};

const OptionSwitches = ({
  options,
  disabled,
  onChange,
}: {
  options: DocdiffOptions;
  disabled?: boolean;
  onChange: (next: DocdiffOptions) => void;
}) => (
  <div className='flex flex-wrap items-center gap-4 text-dns-14N-130'>
    <label className='flex items-center gap-2'>
      <input
        type='checkbox'
        checked={options.ignoreNumbering}
        disabled={disabled}
        onChange={(event) => onChange({ ...options, ignoreNumbering: event.target.checked })}
      />
      番号の違いを無視
    </label>
    <label className='flex items-center gap-2'>
      Word は
      <select
        value={options.wordRevisions}
        disabled={disabled}
        onChange={(event) =>
          onChange({
            ...options,
            wordRevisions: event.target.value as DocdiffOptions['wordRevisions'],
          })
        }
      >
        <option value='accepted'>反映後</option>
        <option value='original'>反映前</option>
      </select>
    </label>
    <label className='flex items-center gap-2'>
      <input
        type='checkbox'
        checked={options.includeChrome}
        disabled={disabled}
        onChange={(event) => onChange({ ...options, includeChrome: event.target.checked })}
      />
      ヘッダーとフッターを含める
    </label>
  </div>
);
