import { useRef, useState, type KeyboardEvent, type RefObject } from 'react';
import { Link, useSearchParams } from 'react-router';
import { useSWRConfig } from 'swr';
import mermaid from 'mermaid';
import { Button } from '@/components/ui/dads/Button';
import { CustomDialog, CustomDialogBody, CustomDialogHeader, CustomDialogPanel } from '@/components/ui/CustomDialog';
import { DocumentIcon } from '@/components/ui/icons/DocumentIcon';
import { useGenerateImage } from '@/features/generate-image/hooks/useGenerateImage';
import type { LedgerFile, LedgerRow } from '@/open-genai/ledger/types';
import { ledgerError, useLedgerConfig, useLedgerRows, useLedgers } from '@/open-genai/ledger/useLedger';
import { teamApi } from '@/lib/fetcher';
import { MODELS } from '@/models';
import type { OfficeAppId } from './kinds';

const EXTENSION: Record<OfficeAppId, string> = {
  'office-word': '.docx',
  'office-excel': '.xlsx',
  'office-powerpoint': '.pptx',
};

const callTool = (iframe: HTMLIFrameElement | null, name: string, args: Record<string, unknown>) =>
  new Promise<string>((resolve, reject) => {
    const target = iframe?.contentWindow;
    if (!target) {
      reject(new Error('not-ready'));
      return;
    }
    const id = crypto.randomUUID();
    const timer = window.setTimeout(() => {
      window.removeEventListener('message', onMessage);
      reject(new Error('timeout'));
    }, 30000);
    const onMessage = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== target) return;
      const data = event.data as { source?: string; type?: string; id?: string; result?: unknown };
      if (data?.source !== 'ibisoffice' || data.type !== 'tool-result' || data.id !== id) return;
      window.clearTimeout(timer);
      window.removeEventListener('message', onMessage);
      resolve(typeof data.result === 'string' ? data.result : JSON.stringify(data.result ?? {}));
    };
    window.addEventListener('message', onMessage);
    target.postMessage({ source: 'open-genai', type: 'tool', id, name, arguments: args }, window.location.origin);
  });

const readQuote = async (iframe: HTMLIFrameElement | null): Promise<string> => {
  try {
    const raw = await callTool(iframe, 'docx_get_selection', {});
    const parsed = JSON.parse(raw) as { selected?: boolean; collapsed?: boolean; text?: string };
    const text = parsed?.text?.trim() || '';
    if (!parsed?.selected || parsed.collapsed || !text) return '';
    return text;
  } catch {
    return '';
  }
};

const toolMessage = (result: string) => {
  try {
    const parsed = JSON.parse(result) as { error?: { code?: string } };
    const code = parsed.error?.code;
    if (code === 'unsupported_operation') {
      return 'この操作は、開いているエディターではまだ使えません。ページを再読み込みしてから、もう一度送ってください。';
    }
    if (code) return '文書には入れられませんでした。';
  } catch {
    return '文書には入れられませんでした。';
  }
  return '';
};

const fileWhen = (value: string) => {
  const date = new Date(value);
  if (!value || Number.isNaN(date.getTime())) return '';
  return date.toLocaleString('ja-JP', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
  });
};

const bodyFile = (row: LedgerRow, extension: string): LedgerFile | undefined => {
  const files = row.files || [];
  const named = (file: LedgerFile) => file.name.toLowerCase().endsWith(extension);
  return files.find((file) => file.role === 'body' && named(file)) || files.find(named);
};

const ROWS_QUERY = 'mine=1&limit=200';

const iconButtonClass =
  'flex size-8 items-center justify-center rounded-8 text-solid-gray-700 hover:bg-solid-gray-50 focus-visible:outline-4 focus-visible:outline-black';

const OpenLedgerIcon = () => (
  <svg width='20' height='20' viewBox='0 -960 960 960' fill='none' aria-hidden={true}>
    <path
      d='M200-120q-33 0-56.5-23.5T120-200v-560q0-33 23.5-56.5T200-840h560q33 0 56.5 23.5T840-760v560q0 33-23.5 56.5T760-120H200Zm0-80h560v-560H200v560Zm80-80h400v-80H280v80Zm0-160h400v-80H280v80Zm0-160h400v-80H280v80Z'
      fill='currentColor'
    />
  </svg>
);

const DeleteIcon = () => (
  <svg width='20' height='20' viewBox='0 -960 960 960' fill='none' aria-hidden={true}>
    <path
      d='M280-120q-33 0-56.5-23.5T200-200v-520h-40v-80h200v-40h240v40h200v80h-40v520q0 33-23.5 56.5T680-120H280Zm400-600H280v520h400v-520ZM360-280h80v-360h-80v360Zm160 0h80v-360h-80v360ZM280-720v520-520Z'
      fill='currentColor'
    />
  </svg>
);

export const LedgerPane = ({ appId, onRowDeleted }: { appId: OfficeAppId; onRowDeleted?: (rowId: string) => void }) => {
  const [params, setSearchParams] = useSearchParams();
  const { mutate } = useSWRConfig();
  const { config, isLoading, unavailable } = useLedgerConfig();
  const ready = !isLoading && config?.enabled !== false && !unavailable;
  const { data: ledgers, isLoading: ledgersLoading } = useLedgers(ready);
  const ledger = ledgers?.ledgers.find((item) => item.source_key === 'office');
  const { data: rowsData, isLoading: rowsLoading } = useLedgerRows(ledger?.id, ROWS_QUERY);
  const [pending, setPending] = useState<{ id: string; name: string } | null>(null);
  const [removing, setRemoving] = useState(false);
  const [note, setNote] = useState('');
  const extension = EXTENSION[appId];
  const rows = (rowsData?.rows || [])
    .filter((row) => !row.deleted_at)
    .map((row) => ({ row, file: bodyFile(row, extension) }))
    .filter((item): item is { row: LedgerRow; file: LedgerFile } => Boolean(item.file))
    .sort((a, b) => (b.row.updated_at || '').localeCompare(a.row.updated_at || ''))
    .slice(0, 30);
  const openRow = (rowId: string, fileId: string) => {
    const next = new URLSearchParams(params);
    next.delete('fresh');
    next.set('local', '1');
    next.set('row', rowId);
    next.set('file', fileId);
    next.set('bound', '1');
    setSearchParams(next);
  };
  const removeRow = async () => {
    if (!pending || !ledger || removing) return;
    setRemoving(true);
    setNote('');
    const rowId = pending.id;
    try {
      await teamApi.post(`ledger/rows/${rowId}/delete`);
    } catch (error) {
      setNote(ledgerError(error, '削除できませんでした。'));
      return;
    } finally {
      setRemoving(false);
    }
    onRowDeleted?.(rowId);
    setPending(null);
    void mutate(`ledger/ledgers/${ledger.id}/rows?${ROWS_QUERY}`, (data?: { rows: LedgerRow[] }) =>
      data && { ...data, rows: data.rows.filter((row) => row.id !== rowId) },
    ).catch(() => undefined);
  };

  if (isLoading || (ready && (ledgersLoading || rowsLoading))) {
    return <p className='px-4 py-4 text-std-16N-170 text-solid-gray-700'>台帳を読んでいます。</p>;
  }
  if (!ready || !ledger) {
    return <p className='px-4 py-4 text-std-16N-170 text-solid-gray-700'>台帳に接続できません。</p>;
  }
  return (
    <div className='flex min-h-0 flex-1 flex-col bg-white'>
      {rows.length === 0 ? (
        <p className='px-3 py-4 text-std-16N-170 text-solid-gray-700'>自分のファイルはまだありません。</p>
      ) : (
        <ul className='m-0 min-h-0 flex-1 list-none overflow-auto p-0'>
          {rows.map(({ row, file }) => {
            const current = params.get('row') === row.id && params.get('file') === file.file_id;
            const when = fileWhen(file.saved_at || row.updated_at);
            return (
              <li
                key={row.id}
                className={`flex items-center gap-2 border-b border-solid-gray-100 px-3 py-1.5 ${
                  current ? 'bg-blue-50' : ''
                }`}
              >
                <button
                  type='button'
                  aria-current={current || undefined}
                  className='flex min-w-0 flex-1 items-start gap-2 py-0.5 text-left'
                  onClick={() => openRow(row.id, file.file_id)}
                >
                  <DocumentIcon className='mt-0.5 size-5 shrink-0 text-solid-gray-700' aria-hidden={true} />
                  <span className='min-w-0'>
                    <span className='block break-words text-std-16N-170 text-solid-gray-900'>{file.name}</span>
                    <time className='block text-dns-14N-130 text-solid-gray-600' dateTime={file.saved_at || row.updated_at || undefined}>
                      {when}
                    </time>
                  </span>
                </button>
                <span className='flex shrink-0 items-center'>
                  <Link
                    to={`/ledger/${ledger.id}/card/${row.id}`}
                    aria-label={`${file.name}を文書台帳で表示`}
                    title='文書台帳で表示'
                    className={iconButtonClass}
                  >
                    <OpenLedgerIcon />
                  </Link>
                  <button
                    type='button'
                    aria-label={`${file.name}を削除`}
                    title='削除'
                    className={iconButtonClass}
                    onClick={() => setPending({ id: row.id, name: file.name })}
                  >
                    <DeleteIcon />
                  </button>
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {note ? <p className='px-3 py-2 text-dns-14N-130 text-solid-gray-700'>{note}</p> : null}
      <CustomDialog isOpen={pending !== null} onClose={() => { if (!removing) setPending(null); }}>
        <CustomDialogPanel className='max-w-md'>
          <CustomDialogHeader>削除</CustomDialogHeader>
          <CustomDialogBody>
            <p className='text-std-16N-170 text-solid-gray-800'>
              「{pending?.name}」を一覧から外します。履歴は残ります。
            </p>
            <div className='mt-4 flex justify-end gap-2'>
              <Button type='button' variant='outline' size='sm' onClick={() => { if (!removing) setPending(null); }} aria-disabled={removing || undefined}>
                キャンセル
              </Button>
              <Button type='button' variant='solid-fill' size='sm' onClick={() => void removeRow()} aria-disabled={removing || undefined}>
                {removing ? '外しています' : '削除'}
              </Button>
            </div>
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </div>
  );
};

const rawBase64 = (value: string) => {
  const marker = 'base64,';
  const at = value.indexOf(marker);
  return at >= 0 ? value.slice(at + marker.length) : value;
};

const mermaidPng = async (code: string) => {
  mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' });
  const { svg } = await mermaid.render(`office-diagram-${crypto.randomUUID()}`, code);
  const parser = new DOMParser();
  const svgElement = parser.parseFromString(svg, 'image/svg+xml').querySelector('svg');
  if (!(svgElement instanceof SVGSVGElement)) {
    throw new Error('図を表示できませんでした');
  }
  const viewBox = svgElement.getAttribute('viewBox')?.split(' ').map(Number) || [0, 0, 0, 0];
  const width = Math.max(svgElement.width.baseVal.value || 0, viewBox[2], 320);
  const height = Math.max(svgElement.height.baseVal.value || 0, viewBox[3], 240);
  const canvas = document.createElement('canvas');
  canvas.width = width * 2;
  canvas.height = height * 2;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('図を表示できませんでした');
  const image = new Image();
  const href = `data:image/svg+xml;base64,${btoa(unescape(encodeURIComponent(svg)))}`;
  image.src = href;
  await new Promise<void>((resolve, reject) => {
    image.onload = () => resolve();
    image.onerror = () => reject(new Error('図を表示できませんでした'));
  });
  context.fillStyle = '#ffffff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(image, 0, 0, canvas.width, canvas.height);
  return rawBase64(canvas.toDataURL('image/png'));
};

type PictureLine = { role: 'user' | 'assistant'; content: string; quote?: string };

export const PicturePane = ({
  appId,
  iframeRef,
}: {
  appId: OfficeAppId;
  iframeRef: RefObject<HTMLIFrameElement | null>;
}) => {
  const { generateImage } = useGenerateImage();
  const [lines, setLines] = useState<PictureLine[]>([]);
  const [draft, setDraft] = useState('');
  const [png, setPng] = useState('');
  const [note, setNote] = useState('');
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);
  const ime = useRef(false);
  const canInsert = appId !== 'office-excel';
  const canSend = Boolean(draft.trim()) && !busy;

  const send = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft('');
    setBusy(true);
    setNote('');
    setStatus(appId === 'office-word' ? '選択を確認しています' : '考えています');
    const quote = appId === 'office-word' ? await readQuote(iframeRef.current) : '';
    const history: PictureLine[] = [...lines, { role: 'user', content: text, ...(quote ? { quote } : {}) }];
    setLines(history);
    setStatus('考えています');
    try {
      const res = await teamApi.post<{ kind?: string; text?: string; prompt?: string }>('office/image', {
        messages: history,
      });
      const reply = (res.data.text || '').trim();
      if (res.data.kind === 'image' && res.data.prompt) {
        setStatus('画像を作っています');
        try {
          const model = MODELS.imageGenModels[0];
          const image = await generateImage(
            {
              textPrompt: [{ text: res.data.prompt, weight: 1 }],
              width: 512,
              height: 512,
              step: 20,
              cfgScale: 7,
              seed: -1,
            },
            model,
          );
          setPng(rawBase64(image));
          setLines([...history, { role: 'assistant', content: reply || '画像にしました。' }]);
        } catch {
          setLines([...history, { role: 'assistant', content: '画像を生成できませんでした。' }]);
        }
      } else {
        setLines([...history, { role: 'assistant', content: reply || 'どんな絵か、教えてください。' }]);
      }
    } catch {
      setLines([...history, { role: 'assistant', content: '画像のやり取りができませんでした。もう一度送ってください。' }]);
    } finally {
      setBusy(false);
      setStatus('');
    }
  };

  const insert = async () => {
    if (!png || busy) return;
    if (!canInsert) {
      setNote('表計算には、まだ画像を入れられません。');
      return;
    }
    setBusy(true);
    setNote('');
    try {
      const word = appId === 'office-word';
      const result = await callTool(iframeRef.current, word ? 'docx_insert_picture' : 'pptx_insert_picture', word
        ? { at: { paragraph: 0, offset: 0 }, data_base64: png }
        : { slide: 1, data_base64: png });
      setNote(toolMessage(result) || (word ? '文書の先頭に入れました。' : '先頭のスライドに入れました。'));
    } catch {
      setNote('エディターが応答しませんでした。文書が開いてからもう一度送ってください。');
    } finally {
      setBusy(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    const native = event.nativeEvent;
    if (native.isComposing || native.keyCode === 229 || ime.current) return;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  return (
    <div className='flex min-h-0 flex-1 flex-col'>
      <div className='flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-x-hidden overflow-y-auto bg-solid-gray-50 px-4 py-4'>
        {lines.length === 0 ? (
          <div className='rounded-12 border border-solid-gray-420 bg-white px-4 py-4'>
            <p className='text-std-16B-170 text-solid-gray-900'>絵を作る</p>
            <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
              描きたいものを書くと、絵の内容を提案します。文書で文章を選んでから送ると、その文章を題材にします。画像にしてよいときは、モデルが画像にします。
              {canInsert
                ? 'できた画像は、文書なら先頭、スライドなら最初のページに入ります。'
                : '表計算には、まだ画像を入れられません。'}
            </p>
          </div>
        ) : null}
        {lines.map((line, index) => {
          const mine = line.role === 'user';
          return (
            <div key={index} className={`flex w-full min-w-0 flex-col ${mine ? 'items-end' : 'items-start'}`}>
              <p
                className={`max-w-full whitespace-pre-wrap break-words rounded-12 px-3 py-2 text-std-16N-170 ${
                  mine ? 'bg-blue-100 text-solid-gray-900' : 'border border-solid-gray-420 bg-white text-solid-gray-800'
                }`}
              >
                {line.content}
              </p>
              {mine && line.quote ? (
                <p className='mt-1 max-w-full whitespace-pre-wrap break-words text-dns-14N-130 text-solid-gray-600'>
                  選択: {line.quote}
                </p>
              ) : null}
            </div>
          );
        })}
        {png ? (
          <div className='rounded-12 border border-solid-gray-420 bg-white p-3'>
            <img src={`data:image/png;base64,${png}`} alt='' className='max-h-64 w-full object-contain' />
            <div className='mt-2 flex justify-end'>
              <Button type='button' variant='outline' size='sm' aria-disabled={!canInsert || busy || undefined} onClick={() => void insert()}>
                文書に入れる
              </Button>
            </div>
          </div>
        ) : null}
        {status ? (
          <p className='flex items-center gap-2 px-1 text-dns-14N-130 text-solid-gray-600' role='status'>
            <span className='size-1.5 shrink-0 animate-pulse rounded-full bg-blue-900' aria-hidden={true} />
            {status}
          </p>
        ) : null}
        {note ? <p className='text-dns-14N-130 text-solid-gray-700'>{note}</p> : null}
      </div>
      <form
        className='border-t border-solid-gray-420 bg-white px-4 py-3'
        onSubmit={(event) => {
          event.preventDefault();
          if (!canSend) return;
          void send();
        }}
      >
        <textarea
          value={draft}
          rows={3}
          className='w-full resize-none rounded-8 border border-solid-gray-420 bg-white px-3 py-2 text-std-16N-170 text-solid-gray-900 outline-none focus:border-blue-900'
          placeholder='夕暮れの庁舎'
          onChange={(event) => setDraft(event.target.value)}
          onCompositionStart={() => {
            ime.current = true;
          }}
          onCompositionEnd={() => {
            window.setTimeout(() => {
              ime.current = false;
            }, 100);
          }}
          onKeyDown={onKeyDown}
        />
        <div className='mt-2 flex items-center justify-end'>
          <Button type='submit' variant='solid-fill' size='sm' aria-disabled={!canSend || undefined}>
            送信
          </Button>
        </div>
        <p className='mt-2 text-dns-14N-130 text-solid-gray-600'>Enter で送信、Shift+Enter で改行。</p>
      </form>
    </div>
  );
};

type DiagramLine = { role: 'user' | 'assistant'; content: string; quote?: string };

export const DiagramPane = ({
  appId,
  iframeRef,
}: {
  appId: OfficeAppId;
  iframeRef: RefObject<HTMLIFrameElement | null>;
}) => {
  const [lines, setLines] = useState<DiagramLine[]>([]);
  const [draft, setDraft] = useState('');
  const [png, setPng] = useState('');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  const ime = useRef(false);
  const canInsert = appId !== 'office-excel';
  const canSend = Boolean(draft.trim()) && !busy;

  const send = async () => {
    const text = draft.trim();
    if (!text || busy) return;
    setDraft('');
    setBusy(true);
    setNote('');
    const quote = appId === 'office-word' ? await readQuote(iframeRef.current) : '';
    const history: DiagramLine[] = [...lines, { role: 'user', content: text, ...(quote ? { quote } : {}) }];
    setLines(history);
    try {
      const res = await teamApi.post<{ kind?: string; text?: string; mermaid?: string }>('office/diagram', {
        messages: history,
      });
      const reply = (res.data.text || '').trim();
      if (res.data.kind === 'diagram' && res.data.mermaid) {
        try {
          setPng(await mermaidPng(res.data.mermaid));
          setLines([...history, { role: 'assistant', content: reply || '図にしました。' }]);
        } catch {
          setLines([...history, { role: 'assistant', content: '図を表示できませんでした。段を直してもう一度送ってください。' }]);
        }
      } else {
        setLines([...history, { role: 'assistant', content: reply || 'どんな流れか、段を教えてください。' }]);
      }
    } catch {
      setLines([...history, { role: 'assistant', content: '図のやり取りができませんでした。もう一度送ってください。' }]);
    } finally {
      setBusy(false);
    }
  };

  const insert = async () => {
    if (!png || busy) return;
    if (!canInsert) {
      setNote('表計算には、まだ画像を入れられません。');
      return;
    }
    setBusy(true);
    setNote('');
    try {
      const word = appId === 'office-word';
      const result = await callTool(iframeRef.current, word ? 'docx_insert_picture' : 'pptx_insert_picture', word
        ? { at: { paragraph: 0, offset: 0 }, data_base64: png }
        : { slide: 1, data_base64: png });
      setNote(toolMessage(result) || (word ? '文書の先頭に入れました。' : '先頭のスライドに入れました。'));
    } catch {
      setNote('エディターが応答しませんでした。文書が開いてからもう一度送ってください。');
    } finally {
      setBusy(false);
    }
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    const native = event.nativeEvent;
    if (native.isComposing || native.keyCode === 229 || ime.current) return;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      void send();
    }
  };

  return (
    <div className='flex min-h-0 flex-1 flex-col'>
      <div className='flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-x-hidden overflow-y-auto bg-solid-gray-50 px-4 py-4'>
        {lines.length === 0 ? (
          <div className='rounded-12 border border-solid-gray-420 bg-white px-4 py-4'>
            <p className='text-std-16B-170 text-solid-gray-900'>図にする</p>
            <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
              描きたいことを書くと、図の案を出します。文書で文章を選んでから送ると、その文章を題材にします。図にしてよいときは、モデルが種類を選んで図にします。
              {canInsert
                ? 'できた図は、文書なら先頭、スライドなら最初のページに入ります。'
                : '表計算には、まだ画像を入れられません。'}
            </p>
          </div>
        ) : null}
        {lines.map((line, index) => {
          const mine = line.role === 'user';
          return (
            <div key={index} className={`flex w-full min-w-0 flex-col ${mine ? 'items-end' : 'items-start'}`}>
              <p
                className={`max-w-full whitespace-pre-wrap break-words rounded-12 px-3 py-2 text-std-16N-170 ${
                  mine ? 'bg-blue-100 text-solid-gray-900' : 'border border-solid-gray-420 bg-white text-solid-gray-800'
                }`}
              >
                {line.content}
              </p>
              {mine && line.quote ? (
                <p className='mt-1 max-w-full whitespace-pre-wrap break-words text-dns-14N-130 text-solid-gray-600'>
                  選択: {line.quote}
                </p>
              ) : null}
            </div>
          );
        })}
        {png ? (
          <div className='rounded-12 border border-solid-gray-420 bg-white p-3'>
            <img src={`data:image/png;base64,${png}`} alt='' className='max-h-64 w-full object-contain' />
            <div className='mt-2 flex justify-end'>
              <Button type='button' variant='outline' size='sm' aria-disabled={!canInsert || busy || undefined} onClick={() => void insert()}>
                文書に入れる
              </Button>
            </div>
          </div>
        ) : null}
        {busy ? (
          <p className='flex items-center gap-2 px-1 text-dns-14N-130 text-solid-gray-600' role='status'>
            <span className='size-1.5 shrink-0 animate-pulse rounded-full bg-blue-900' aria-hidden={true} />
            考えています
          </p>
        ) : null}
        {note ? <p className='text-dns-14N-130 text-solid-gray-700'>{note}</p> : null}
      </div>
      <form
        className='border-t border-solid-gray-420 bg-white px-4 py-3'
        onSubmit={(event) => {
          event.preventDefault();
          if (!canSend) return;
          void send();
        }}
      >
        <textarea
          value={draft}
          rows={3}
          className='w-full resize-none rounded-8 border border-solid-gray-420 bg-white px-3 py-2 text-std-16N-170 text-solid-gray-900 outline-none focus:border-blue-900'
          placeholder='朝起きて会社に行くまでの流れ'
          onChange={(event) => setDraft(event.target.value)}
          onCompositionStart={() => {
            ime.current = true;
          }}
          onCompositionEnd={() => {
            window.setTimeout(() => {
              ime.current = false;
            }, 100);
          }}
          onKeyDown={onKeyDown}
        />
        <div className='mt-2 flex items-center justify-end'>
          <Button type='submit' variant='solid-fill' size='sm' aria-disabled={!canSend || undefined}>
            送信
          </Button>
        </div>
        <p className='mt-2 text-dns-14N-130 text-solid-gray-600'>Enter で送信、Shift+Enter で改行。</p>
      </form>
    </div>
  );
};
