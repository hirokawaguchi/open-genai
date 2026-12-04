import { useRef, useState, type KeyboardEvent, type ReactNode, type RefObject } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { Switch } from '@/components/ui/Switch';
import { DiagramIcon } from '@/components/ui/icons/DiagramIcon';
import { DocumentIcon } from '@/components/ui/icons/DocumentIcon';
import { ImageIcon } from '@/components/ui/icons/ImageIcon';
import { SearchIcon } from '@/components/ui/icons/SearchIcon';
import { KnowledgeSelectDialog } from '@/features/chat/components/KnowledgeSelectDialog';
import { formatKnowledgeContext, searchKnowledge } from '@/features/chat/knowledgeSearch';
import type { KnowledgePick } from '@/features/chat/stores/useChatStore';
import { useWebSearchConfig } from '@/features/chat/hooks/useWebSearchConfig';
import { formatWebSearchContext, searchWeb } from '@/features/chat/webSearch';
import { ApiError, teamApi } from '@/lib/fetcher';
import type { OfficeAppId } from './kinds';
import { DiagramPane, LedgerPane, PicturePane } from './OfficePanes';

type OfficeSelection = {
  selected: boolean;
  collapsed?: boolean;
  text?: string;
  place?: string;
  start?: { paragraph: number; offset: number };
  end?: { paragraph: number; offset: number };
};

type ChatMessage = {
  role: 'user' | 'assistant' | 'tool';
  content: string;
  name?: string;
  selection?: OfficeSelection;
};

type CopilotReply =
  | { kind: 'message'; text: string }
  | { kind: 'tool'; name: string; arguments: Record<string, unknown> };

const MAX_ROUNDS = 12;
const MAX_TOOL_CHARS = 12000;

const WORKING: Record<string, string> = {
  docx_get_text: '文書を読んでいます',
  docx_find_text: '文書を検索しています',
  docx_replace_text: '文章を書き換えています',
  docx_insert_text: '文書に書いています',
  docx_insert_paragraph: '段落を足しています',
  docx_write_draft: '文書に書いています',
  xlsx_list_sheets: 'シートを確認しています',
  xlsx_get_cells: 'セルを読んでいます',
  xlsx_set_cells: 'セルを書き換えています',
  pptx_list_slides: 'スライドを確認しています',
  pptx_get_slide: 'スライドを読んでいます',
  pptx_set_shape_text: 'スライドの文字を書き換えています',
};

const DONE: Record<string, string> = {
  docx_get_text: '文書を読みました',
  docx_find_text: '文書を検索しました',
  docx_replace_text: '文章を書き換えました',
  docx_insert_text: '文書に書きました',
  docx_insert_paragraph: '段落を足しました',
  docx_write_draft: '文書に書きました',
  xlsx_list_sheets: 'シートを確認しました',
  xlsx_get_cells: 'セルを読みました',
  xlsx_set_cells: 'セルを書き換えました',
  pptx_list_slides: 'スライドを確認しました',
  pptx_get_slide: 'スライドを読みました',
  pptx_set_shape_text: 'スライドの文字を書き換えました',
};

const statusOf = (name: string | undefined, table: Record<string, string>) =>
  (name && table[name]) || '文書を確認しています';

const EDIT_TOOLS = new Set([
  'docx_replace_text',
  'docx_insert_text',
  'docx_insert_paragraph',
  'docx_write_draft',
  'xlsx_set_cells',
  'pptx_set_shape_text',
]);

const FAILURE: Record<string, string> = {
  unsupported_operation:
    'この操作は、開いているエディターではまだ使えません。ページを再読み込みしてから、もう一度送ってください。',
  not_ready: 'エディターの準備ができていません。文書が開いてからもう一度送ってください。',
  invalid_argument: '指示の形が合わなかったので、文書は変えていません。',
  out_of_range: '指定した位置が文書の範囲外だったので、文書は変えていません。',
  edit_rejected: '文書側がその編集を拒んだので、変えていません。',
};

const toolErrorCode = (result: string) => {
  try {
    const parsed = JSON.parse(result) as { error?: { code?: unknown } };
    return typeof parsed.error?.code === 'string' ? parsed.error.code : '';
  } catch {
    return '';
  }
};

const toolFailureText = (code: string) => FAILURE[code] || '文書は変えていません。';

const errorText = (error: unknown) => {
  if (error instanceof ApiError && error.data && typeof error.data === 'object') {
    const message = (error.data as { error?: unknown }).error;
    if (typeof message === 'string' && message) return message;
  }
  return 'モデルに接続できませんでした。もう一度送ってください。';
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

const readSelection = async (iframe: HTMLIFrameElement | null): Promise<OfficeSelection | undefined> => {
  try {
    const raw = await callTool(iframe, 'docx_get_selection', {});
    const parsed = JSON.parse(raw) as OfficeSelection;
    if (!parsed || parsed.selected !== true) return undefined;
    return parsed;
  } catch {
    return undefined;
  }
};

const isToolJson = (content: string) => {
  const text = content.trim();
  return text.startsWith('{') && text.includes('"tool"');
};

type Pane = 'chat' | 'ledger' | 'image' | 'diagram';

const RAIL: { id: Pane; label: string; icon: (props: { className?: string }) => ReactNode }[] = [
  { id: 'chat', label: 'チャット', icon: ChatIcon },
  { id: 'ledger', label: '文書台帳', icon: DocumentIcon },
  { id: 'image', label: '画像', icon: ImageIcon },
  { id: 'diagram', label: '図', icon: DiagramIcon },
];

function ChatIcon(props: { className?: string }) {
  return (
    <svg className={props.className} width='24' height='24' viewBox='0 -960 960 960' fill='none' aria-hidden={true}>
      <path
        d='M240-400h320v-80H240v80Zm0-120h480v-80H240v80Zm0-120h480v-80H240v80ZM80-80v-720q0-33 23.5-56.5T160-880h640q33 0 56.5 23.5T880-800v480q0 33-23.5 56.5T800-240H240L80-80Zm126-240h594v-480H160v525l46-45Zm-46 0v-480 480Z'
        fill='currentColor'
      />
    </svg>
  );
}

/**
 * 開いている文書の右に置くチャット。指示はサーバへ送り、ツールは iframe の中で実行する。
 * 文書のバイト列はサーバへ送らない。
 */
export const OfficeCopilot = ({
  appId,
  iframeRef,
}: {
  appId: OfficeAppId;
  iframeRef: RefObject<HTMLIFrameElement | null>;
}) => {
  const [pane, setPane] = useState<Pane | null>('chat');
  const [webSearchOn, setWebSearchOn] = useState(false);
  const [knowledgeOpen, setKnowledgeOpen] = useState(false);
  const [knowledgePicks, setKnowledgePicks] = useState<KnowledgePick[]>([]);
  const { enabled: webSearchEnabled } = useWebSearchConfig();
  const [draft, setDraft] = useState('');
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [working, setWorking] = useState<string | null>(null);
  const busy = useRef(false);
  const ime = useRef(false);
  const listRef = useRef<HTMLDivElement>(null);

  const scrollDown = () => {
    const list = listRef.current;
    if (list) list.scrollTop = list.scrollHeight;
  };

  const send = async () => {
    const text = draft.trim();
    if (!text || busy.current) return;
    busy.current = true;
    setDraft('');
    setWorking('選択を確認しています');
    const selection = appId === 'office-word' ? await readSelection(iframeRef.current) : undefined;
    const history: ChatMessage[] = [...messages, { role: 'user', content: text, ...(selection ? { selection } : {}) }];
    setMessages(history);
    let context = '';
    try {
      if (knowledgePicks.length > 0) {
        setWorking('ナレッジを検索しています');
        const found = await searchKnowledge(text, knowledgePicks);
        context = formatKnowledgeContext(found.passages ?? []);
      }
      if (webSearchEnabled && webSearchOn) {
        setWorking('Webを検索しています');
        const prior = history
          .filter((item) => item.role === 'user' || item.role === 'assistant')
          .slice(-6)
          .map((item) => ({ role: item.role, content: item.content }));
        const found = await searchWeb(text, prior);
        const web = formatWebSearchContext(found.passages ?? []);
        context = context ? `${context}\n\n${web}` : web;
      }
    } catch {
      history.push({ role: 'assistant', content: '参照を集められませんでした。もう一度送ってください。' });
      setMessages([...history]);
      setWorking(null);
      busy.current = false;
      return;
    }
    setWorking('考えています');
    try {
      for (let round = 0; round < MAX_ROUNDS; round += 1) {
        const res = await teamApi.post<CopilotReply>('office/copilot', { app: appId, messages: history, context });
        const reply = res.data;
        if (reply.kind === 'message') {
          history.push({ role: 'assistant', content: reply.text });
          setMessages([...history]);
          setWorking(null);
          return;
        }
        if (reply.kind !== 'tool') {
          history.push({ role: 'assistant', content: '応答を受け取れませんでした。もう一度送ってください。' });
          setMessages([...history]);
          setWorking(null);
          return;
        }
        setWorking(statusOf(reply.name, WORKING));
        setMessages([...history]);
        let result: string;
        try {
          result = await callTool(iframeRef.current, reply.name, reply.arguments);
        } catch {
          history.push({
            role: 'assistant',
            content: 'エディターが応答しませんでした。文書が開いてからもう一度送ってください。',
          });
          setMessages([...history]);
          setWorking(null);
          return;
        }
        const failure = toolErrorCode(result);
        if (failure) {
          history.push({ role: 'assistant', content: toolFailureText(failure) });
          setMessages([...history]);
          setWorking(null);
          return;
        }
        history.push({
          role: 'assistant',
          content: JSON.stringify({ tool: reply.name, arguments: reply.arguments }),
        });
        history.push({
          role: 'tool',
          name: reply.name,
          content: result.length > MAX_TOOL_CHARS ? `${result.slice(0, MAX_TOOL_CHARS)}…` : result,
        });
        setMessages([...history]);
        if (EDIT_TOOLS.has(reply.name)) {
          setWorking(null);
          return;
        }
      }
      history.push({
        role: 'assistant',
        content: '手順が長くなったので、ここで止めています。続きがあればもう一度送ってください。',
      });
      setMessages([...history]);
      setWorking(null);
    } catch (error) {
      history.push({ role: 'assistant', content: errorText(error) });
      setMessages([...history]);
      setWorking(null);
    } finally {
      busy.current = false;
      window.setTimeout(scrollDown, 0);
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

  const canSend = Boolean(draft.trim()) && working === null;
  const openPane = (id: Pane) => setPane((current) => (current === id ? null : id));

  return (
    <div className='flex h-full shrink-0'>
      {pane ? (
        <section className='absolute inset-y-0 right-12 z-20 flex w-[360px] min-w-0 max-w-[calc(100%-3rem)] flex-col overflow-hidden border-l border-solid-gray-420 bg-white shadow-2 min-[1080px]:static min-[1080px]:right-auto min-[1080px]:shadow-none'>
      <div className='flex items-center justify-between gap-3 border-b border-solid-gray-420 px-4 py-3'>
        <p className='text-std-16B-170 text-solid-gray-900'>{RAIL.find((item) => item.id === pane)?.label}</p>
        <Button type='button' variant='text' size='sm' onClick={() => setPane(null)}>
          閉じる
        </Button>
      </div>
      {pane === 'chat' ? (
      <>
      <div ref={listRef} className='flex min-h-0 min-w-0 flex-1 flex-col gap-3 overflow-x-hidden overflow-y-auto bg-solid-gray-50 px-4 py-4'>
        {messages.length === 0 ? (
          <div className='rounded-12 border border-solid-gray-420 bg-white px-4 py-4'>
            <p className='text-std-16B-170 text-solid-gray-900'>開いている文書への指示</p>
            <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
              案を出します。入れると答えたときだけ、文書が変わります。選んだ文字があれば、その範囲の話になります。
            </p>
          </div>
        ) : null}
        {messages.map((message, index) => {
          if (message.role === 'assistant' && isToolJson(message.content)) return null;
          if (message.role === 'tool') {
            return (
              <p key={index} className='flex items-center gap-2 px-1 text-dns-14N-130 text-solid-gray-600'>
                <span className='size-1.5 shrink-0 rounded-full bg-blue-900' aria-hidden={true} />
                {statusOf(message.name, DONE)}
              </p>
            );
          }
          const mine = message.role === 'user';
          const picked = mine && message.selection?.text ? message.selection.text : '';
          return (
            <div key={index} className={`flex w-full min-w-0 flex-col ${mine ? 'items-end' : 'items-start'}`}>
              <p
                className={`max-w-full whitespace-pre-wrap break-words rounded-12 px-3 py-2 text-std-16N-170 ${
                  mine
                    ? 'bg-blue-100 text-solid-gray-900'
                    : 'border border-solid-gray-420 bg-white text-solid-gray-800'
                }`}
              >
                {message.content}
              </p>
              {picked ? (
                <p className='mt-1 max-w-full whitespace-pre-wrap break-words text-dns-14N-130 text-solid-gray-600'>
                  選択: {picked}
                </p>
              ) : null}
            </div>
          );
        })}
        {working ? (
          <p className='flex items-center gap-2 px-1 text-dns-14N-130 text-solid-gray-600' role='status'>
            <span className='size-1.5 shrink-0 animate-pulse rounded-full bg-blue-900' aria-hidden={true} />
            {working}
          </p>
        ) : null}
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
          placeholder='指示を書く'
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
        <div className='mt-2 flex flex-wrap items-center gap-2'>
          <Button
            type='button'
            variant={knowledgePicks.length > 0 ? 'solid-fill' : 'outline'}
            size='sm'
            aria-pressed={knowledgePicks.length > 0}
            className='inline-flex items-center gap-1'
            onClick={() => setKnowledgeOpen(true)}
          >
            <SearchIcon aria-hidden={true} className='size-5 shrink-0' />
            {knowledgePicks.length > 0 ? `ナレッジ（${knowledgePicks.length}）` : 'ナレッジ選択'}
          </Button>
          {webSearchEnabled ? (
            <Switch
              checked={webSearchOn}
              onSwitch={setWebSearchOn}
              label={webSearchOn ? 'Web検索 On' : 'Web検索 Off'}
            />
          ) : null}
        </div>
        {knowledgePicks.length > 0 ? (
          <ul className='m-0 mt-2 flex list-none flex-wrap gap-2 p-0'>
            {knowledgePicks.map((pick) => (
              <li key={`${pick.scope}:${pick.tag}`}>
                <button
                  type='button'
                  className='rounded-full border border-solid-gray-420 px-3 py-1 text-dns-14N-130 text-solid-gray-800'
                  onClick={() =>
                    setKnowledgePicks((current) =>
                      current.filter((item) => item.scope !== pick.scope || item.tag !== pick.tag),
                    )
                  }
                >
                  {pick.scopeName} / {pick.tag}
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        <div className='mt-2 flex items-center justify-end'>
          <Button type='submit' variant='solid-fill' size='sm' aria-disabled={!canSend || undefined}>
            送信
          </Button>
        </div>
        <p className='mt-2 text-dns-14N-130 text-solid-gray-600'>
          Enter で送信、Shift+Enter で改行。保存するまで台帳には書きません。
        </p>
      </form>
      </>
      ) : null}
      {pane === 'ledger' ? <LedgerPane appId={appId} /> : null}
      {pane === 'image' ? <PicturePane appId={appId} iframeRef={iframeRef} /> : null}
      {pane === 'diagram' ? <DiagramPane appId={appId} iframeRef={iframeRef} /> : null}
        </section>
      ) : null}
      <nav className='flex w-12 shrink-0 flex-col items-center gap-1 border-l border-solid-gray-420 bg-white py-2' aria-label='文書の操作'>
        {RAIL.map((item) => {
          const Icon = item.icon;
          const selected = pane === item.id;
          return (
            <button
              key={item.id}
              type='button'
              aria-label={item.label}
              aria-pressed={selected}
              title={item.label}
              className={`flex size-11 items-center justify-center rounded-8 focus-visible:outline-4 focus-visible:outline-black ${
                selected ? 'bg-blue-50 text-blue-900' : 'text-solid-gray-700 hover:bg-solid-gray-50'
              }`}
              onClick={() => openPane(item.id)}
            >
              <Icon className='size-6' />
            </button>
          );
        })}
      </nav>
      <KnowledgeSelectDialog
        isOpen={knowledgeOpen}
        picks={knowledgePicks}
        onChange={setKnowledgePicks}
        onClose={() => setKnowledgeOpen(false)}
      />
    </div>
  );
};
