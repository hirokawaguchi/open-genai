import { Menu, MenuButton, MenuItem, MenuItems } from '@headlessui/react';
import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useSearchParams } from 'react-router';
import { AutoResizeTextarea } from '@/components/ui/AutoResizeTextarea';
import { PageTitle } from '@/components/PageTitle';
import { Button } from '@/components/ui/dads/Button';
import { SupportText } from '@/components/ui/dads/SupportText';
import { AttachmentIcon } from '@/components/ui/icons/AttachmentIcon';
import { SendIcon } from '@/components/ui/icons/SendIcon';
import { Switch } from '@/components/ui/Switch';
import { useWebSearchConfig } from '@/features/chat/hooks/useWebSearchConfig';
import { useAuth } from '@/hooks/useAuth';
import { useSubmitKey } from '@/hooks/useSubmitKey';
import { canOpenInAppBrowser, openBrowserSurface } from '@/open-genai/browser/browserWindow';
import { requestSubmitOnEnter } from '@/utils/keyboard';
import {
  activeMention,
  filterMentions,
  mentionIdsIn,
  mentionTargets,
  splitMentionText,
  type MentionTarget,
} from './mentions';
import { StampImage, StampMenu } from './stamps';
import type {
  TalkAttachment,
  TalkBookmark,
  TalkMessage,
  TalkProposal,
  TalkReaction,
  TalkRoom,
  TalkStamp,
} from './types';
import { TalkFilePreview } from './TalkFilePreview';
import {
  noteTyping,
  useTalkActions,
  useTalkConfig,
  useTalkDirectory,
  useTalkBookmarks,
  useTalkMessages,
  useTalkPresence,
  useTalkRoom,
  useTalkRooms,
  useTalkTeams,
} from './useTalk';

const TALK_URL = /https?:\/\/[^\s<>"']+/g;

const linkNodes = (text: string, keyPrefix: string, onOpen: (url: string) => void): ReactNode[] => {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(TALK_URL)) {
    const raw = match[0];
    const start = match.index ?? 0;
    const href = raw.replace(/[.,);:]+$/, '');
    const trailing = raw.slice(href.length);
    if (start > last) nodes.push(text.slice(last, start));
    nodes.push(
      <button
        key={`${keyPrefix}-${start}-${href}`}
        type='button'
        className='break-all text-left text-blue-900 underline'
        onClick={() => onOpen(href)}
      >
        {href}
      </button>,
    );
    if (trailing) nodes.push(trailing);
    last = start + raw.length;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
};

const fileToBase64 = (file: File) =>
  new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || '').split(',')[1] || '');
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(file);
  });

const reactionCounts = (reactions: TalkReaction[]) => {
  const counts = new Map<string, number>();
  for (const reaction of reactions) {
    counts.set(reaction.stampId, (counts.get(reaction.stampId) ?? 0) + 1);
  }
  return [...counts.entries()].map(([stampId, count]) => ({ stampId, count }));
};

const AVATAR_TONES = [
  'bg-blue-100 text-blue-900',
  'bg-green-50 text-green-900',
  'bg-yellow-100 text-yellow-900',
  'bg-orange-100 text-orange-800',
];

const avatarMark = (name: string) => {
  const trimmed = name.trim();
  if (!trimmed) return '?';
  if (/^[A-Za-z0-9]/.test(trimmed)) {
    const letters = trimmed
      .split(/\s+/)
      .filter(Boolean)
      .slice(0, 2)
      .map((word) => [...word][0] ?? '')
      .join('');
    return (letters || [...trimmed][0] || '?').toUpperCase();
  }
  return [...trimmed][0] ?? '?';
};

const messagePlain = (message: TalkMessage) => {
  const text = message.kind === 'stamp' ? message.stampLabel || message.stampId : message.body.trim();
  const files = message.attachments.map((file) => file.filename);
  return [text, ...files].filter(Boolean).join('\n');
};

const quoteDraft = (message: TalkMessage) =>
  messagePlain(message)
    .split('\n')
    .map((line) => `> ${line}`)
    .join('\n');

const leadingQuote = (body: string) => {
  const lines = body.split('\n');
  if (!lines[0]?.startsWith('> ') && lines[0] !== '>') return null;
  const quoted: string[] = [];
  let index = 0;
  while (index < lines.length && (lines[index].startsWith('> ') || lines[index] === '>')) {
    quoted.push(lines[index].startsWith('> ') ? lines[index].slice(2) : '');
    index += 1;
  }
  if (lines[index] === '') index += 1;
  const text = quoted.join('\n').trim();
  if (!text) return null;
  return { text, rest: lines.slice(index).join('\n') };
};

const talkMessageUrl = (roomId: string, messageId: string) => {
  const url = new URL('/talk', window.location.origin);
  url.searchParams.set('room', roomId);
  url.searchParams.set('message', messageId);
  return url.toString();
};

const avatarTone = (id: string) => {
  let hash = 0;
  for (const char of id) hash = (hash * 31 + char.charCodeAt(0)) >>> 0;
  return AVATAR_TONES[hash % AVATAR_TONES.length];
};

const BUBBLE_RADIUS_MINE =
  'rounded-tl-[1.25rem] rounded-tr-[1.25rem] rounded-bl-[1.25rem] rounded-br-[0.35rem]';
const BUBBLE_RADIUS_OTHER =
  'rounded-tl-[1.25rem] rounded-tr-[1.25rem] rounded-br-[1.25rem] rounded-bl-[0.35rem]';

const TalkAvatar = ({ name, userId, agent }: { name: string; userId: string; agent: boolean }) => (
  <span
    className={`inline-flex size-9 shrink-0 items-center justify-center rounded-full font-bold leading-none ${
      [...avatarMark(name)].length > 1 ? 'text-dns-14N-130' : 'text-std-16B-170'
    } ${agent ? 'bg-blue-900 text-white' : avatarTone(userId || name)}`}
    title={name}
    aria-hidden={true}
  >
    {agent ? 'AI' : avatarMark(name)}
  </span>
);

const KIND_LABEL: Record<TalkProposal['kind'], string> = {
  chosei_event: '日程調整を作る',
  ledger_row: '台帳に行を登録する',
  task_issue: '課題を登録する',
  notebook_source: 'ノートに渡す',
};

export const TalkPage = () => {
  const [params, setParams] = useSearchParams();
  const roomQuery = params.get('room');
  const messageQuery = params.get('message');
  const { config, error: configError, isLoading } = useTalkConfig();
  const enabled = config?.enabled === true;
  const stamps = config?.stamps ?? [];
  const rooms = useTalkRooms(enabled);
  const bookmarks = useTalkBookmarks(enabled);
  const actions = useTalkActions();
  const [roomId, setRoomId] = useState<string | null>(roomQuery);
  const [creating, setCreating] = useState(false);
  const [bookmarksOpen, setBookmarksOpen] = useState(false);
  const listed = (id: string | null) => (id && rooms.rooms.some((room) => room.id === id) ? id : null);
  const activeId = listed(roomQuery) || listed(roomId) || (rooms.isLoading ? null : (rooms.rooms[0]?.id ?? null));
  const focusMessageId = activeId && activeId === roomQuery ? messageQuery : null;

  const openRoom = (nextRoomId: string, messageId?: string) => {
    setRoomId(nextRoomId);
    const next = new URLSearchParams();
    next.set('room', nextRoomId);
    if (messageId) next.set('message', messageId);
    setParams(next, { replace: true });
  };

  const refresh = async () => {
    await rooms.mutate();
  };

  return (
    <div className='relative flex h-[calc(100dvh-var(--header-height))] min-h-0 flex-col bg-white'>
      <PageTitle title='トーク' />
      <header className='flex shrink-0 items-center gap-2 border-b border-solid-gray-420 px-3 py-2'>
        <h1 className='text-std-16B-170 text-solid-gray-900'>トーク</h1>
        <p className='hidden min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600 lg:block'>
          エージェントへの指示は、登録するを押すまで各アプリに書きません。
        </p>
        {enabled && (
          <Button type='button' variant='outline' size='sm' onClick={() => setBookmarksOpen(true)}>
            ブックマーク
          </Button>
        )}
        {enabled && (
          <Button type='button' variant='outline' size='sm' onClick={() => void refresh()}>
            更新
          </Button>
        )}
      </header>

      {(isLoading || (enabled && rooms.isLoading)) && (
        <p className='px-4 py-3 text-std-16N-170 text-solid-gray-700'>読み込んでいます…</p>
      )}

      {(configError || (!isLoading && config?.enabled === false)) && (
        <div className='m-4 rounded-8 border border-solid-gray-420 bg-solid-gray-50 px-4 py-4' role='status'>
          <p className='text-std-16B-150 text-solid-gray-900'>トークは現在利用できません</p>
          <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
            {config?.error || 'profile talk で起動してください。'}
          </p>
          <pre className='mt-3 overflow-x-auto rounded-4 bg-white p-3 text-dns-14N-130 text-solid-gray-800'>
            docker compose --profile talk up -d --build{'\n'}# または .env に COMPOSE_PROFILES=talk
          </pre>
        </div>
      )}

      {enabled && (
        <div className='flex min-h-0 flex-1'>
          <aside className='flex w-64 shrink-0 flex-col border-r border-solid-gray-420'>
            <div className='border-b border-solid-gray-420 p-2'>
              <Button type='button' variant='solid-fill' size='sm' onClick={() => setCreating(true)}>
                部屋を作る
              </Button>
            </div>
            <ul className='min-h-0 flex-1 overflow-y-auto'>
              {rooms.rooms.length === 0 && (
                <li className='px-3 py-4 text-dns-14N-130 text-solid-gray-600'>部屋はまだありません。</li>
              )}
              {rooms.rooms.map((room) => (
                <li key={room.id}>
                  <button
                    type='button'
                    className={`block w-full px-3 py-2 text-left ${
                      room.id === activeId ? 'bg-blue-50' : 'hover:bg-solid-gray-50'
                    }`}
                    onClick={() => openRoom(room.id)}
                  >
                    <span className='flex items-center gap-2'>
                      <span className='min-w-0 flex-1 truncate text-std-16N-170 text-solid-gray-900'>{room.name}</span>
                      {(room.unread ?? 0) > 0 && (
                        <span className='rounded-full bg-blue-900 px-2 text-dns-14N-130 text-white'>{room.unread}</span>
                      )}
                    </span>
                    {room.preview && (
                      <span className='block truncate text-dns-14N-130 text-solid-gray-600'>{room.preview}</span>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          </aside>
          {activeId ? (
            <RoomPane
              roomId={activeId}
              focusMessageId={focusMessageId}
              stamps={stamps}
              bridgeEnabled={Boolean(config?.bridge?.enabled)}
              bridgeGateways={config?.bridge?.gateways ?? []}
              onRenamed={() => void rooms.mutate()}
              onDeleted={() => {
                setRoomId(null);
                void rooms.mutate();
              }}
            />
          ) : (
            <p className='p-6 text-std-16N-170 text-solid-gray-700'>左から部屋を選ぶか、新しく作ってください。</p>
          )}
        </div>
      )}

      {bookmarksOpen && (
        <BookmarkDialog
          bookmarks={bookmarks.bookmarks}
          busy={actions.busy}
          onClose={() => setBookmarksOpen(false)}
          onOpen={(item) => {
            openRoom(item.roomId, item.messageId);
            setBookmarksOpen(false);
          }}
          onRemove={async (messageId) => {
            const done = await actions.removeBookmark(messageId);
            if (done) await bookmarks.mutate();
          }}
        />
      )}

      {creating && (
        <CreateRoom
          busy={actions.busy}
          error={actions.error}
          onClose={() => setCreating(false)}
          onCreate={async (name, memberIds) => {
            const room = await actions.createRoom(name, memberIds);
            if (room) {
              openRoom(room.id);
              setCreating(false);
              await rooms.mutate();
            }
          }}
        />
      )}
    </div>
  );
};

const RoomPane = ({
  roomId,
  focusMessageId,
  stamps,
  bridgeEnabled,
  bridgeGateways,
  onRenamed,
  onDeleted,
}: {
  roomId: string;
  focusMessageId: string | null;
  stamps: TalkStamp[];
  bridgeEnabled: boolean;
  bridgeGateways: string[];
  onRenamed: () => void;
  onDeleted: () => void;
}) => {
  const roomState = useTalkRoom(roomId, true);
  const messages = useTalkMessages(roomId, true);
  const roomList = useTalkRooms(true);
  const bookmarks = useTalkBookmarks(true);
  const actions = useTalkActions();
  const teams = useTalkTeams(true);
  const [body, setBody] = useState('');
  const [caret, setCaret] = useState(0);
  const [mentionIndex, setMentionIndex] = useState(0);
  const [mentionClosed, setMentionClosed] = useState<string | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [pending, setPending] = useState<{ body: string; files: string[]; seen: string[] } | null>(null);
  const [waitingAgent, setWaitingAgent] = useState(false);
  const [webSearchOn, setWebSearchOn] = useState(false);
  const { enabled: webSearchEnabled } = useWebSearchConfig();
  const [pii, setPii] = useState('');
  const [membersOpen, setMembersOpen] = useState(false);
  const [previewFile, setPreviewFile] = useState<TalkAttachment | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [nameDraft, setNameDraft] = useState('');
  const [linking, setLinking] = useState(false);
  const [bridgeDraft, setBridgeDraft] = useState('');
  const [forwarding, setForwarding] = useState<TalkMessage | null>(null);
  const [actionNote, setActionNote] = useState('');
  const { hint } = useSubmitKey();
  const { data: session } = useAuth();
  const room = roomState.room;
  const selfId = String(session?.tokens?.idToken?.payload.sub || session?.tokens?.idToken?.payload.email || '');
  const canManage = Boolean(selfId && room?.creatorId === selfId);
  const targets = mentionTargets(room?.members ?? []);
  const scrollerRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const stickRef = useRef(true);
  const jumpedRef = useRef('');
  const sendingRef = useRef(false);
  const typingAt = useRef(0);
  const browserWindowRef = useRef<Window | null>(null);
  const [browserNotice, setBrowserNotice] = useState('');
  const presence = useTalkPresence(roomId, true);
  const echoed =
    pending != null &&
    messages.messages.some(
      (message) =>
        !pending.seen.includes(message.id) &&
        message.kind !== 'agent' &&
        message.kind !== 'system' &&
        message.body === pending.body &&
        message.attachments.map((file) => file.filename).join('\n') === pending.files.join('\n'),
    );
  const showPending = pending != null && !echoed;
  const typingLine =
    presence.typing.length > 0
      ? `${presence.typing.map((item) => `${item.displayName}さん`).join('、')}が入力しています`
      : '';
  const searching = (waitingAgent && webSearchOn) || presence.agentSearching;
  const agentLine = searching
    ? 'Webを検索して回答を作成しています'
    : waitingAgent || presence.agentComposing
      ? 'エージェントが回答を作成しています'
      : '';
  const tail = messages.messages[messages.messages.length - 1];
  const tailKey = `${roomId}:${messages.messages.length}:${tail?.id ?? ''}:${tail?.body.length ?? 0}:${showPending ? 'p' : ''}`;

  const scrollToLatest = () => {
    const el = scrollerRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
  };

  useEffect(() => {
    setPending(null);
    setWaitingAgent(false);
    setPreviewFile(null);
    setRenaming(false);
    setForwarding(null);
    setActionNote('');
  }, [roomId]);

  useEffect(() => {
    if (!body.trim()) return;
    const now = Date.now();
    if (now - typingAt.current < 1500) return;
    typingAt.current = now;
    void noteTyping(roomId);
  }, [body, roomId]);

  useLayoutEffect(() => {
    if (focusMessageId) {
      stickRef.current = false;
      return;
    }
    stickRef.current = true;
    scrollToLatest();
  }, [roomId, focusMessageId]);

  useLayoutEffect(() => {
    if (!focusMessageId) {
      jumpedRef.current = '';
      return;
    }
    const el = document.getElementById(`talk-msg-${focusMessageId}`);
    if (!el || jumpedRef.current === focusMessageId) return;
    jumpedRef.current = focusMessageId;
    stickRef.current = false;
    el.scrollIntoView({ block: 'center' });
  }, [focusMessageId, messages.messages]);

  useLayoutEffect(() => {
    if (stickRef.current) scrollToLatest();
  }, [tailKey]);

  useLayoutEffect(() => {
    const content = contentRef.current;
    if (!content) return;
    const observer = new ResizeObserver(() => {
      if (stickRef.current) scrollToLatest();
    });
    observer.observe(content);
    return () => observer.disconnect();
  }, [roomId]);

  const submit = async () => {
    if (sendingRef.current) return;
    const tooBig = files.find((file) => file.size > 15 * 1024 * 1024);
    const total = files.reduce((sum, file) => sum + file.size, 0);
    if (files.length > 5 || tooBig || total > 20 * 1024 * 1024) {
      actions.setError('添付は5件まで、1件15MB、合計20MBまでです');
      return;
    }
    const draft = body;
    const draftFiles = files;
    if (!draft.trim() && draftFiles.length === 0) return;
    const mentionIds = mentionIdsIn(draft, targets);
    const encoded = await Promise.all(
      draftFiles.map(async (file) => ({
        filename: file.name,
        mediaType: file.type,
        data: await fileToBase64(file),
      })),
    );
    sendingRef.current = true;
    setBody('');
    setCaret(0);
    setFiles([]);
    setPending({
      body: draft,
      files: draftFiles.map((file) => file.name),
      seen: messages.messages.map((message) => message.id),
    });
    setWaitingAgent(mentionIds.includes('agent'));
    stickRef.current = true;
    try {
    const sent = await actions.send(roomId, {
      body: draft,
      mentionIds,
      files: encoded,
      webSearch: webSearchOn && mentionIds.includes('agent'),
    });
      if (!sent) {
        setBody((current) => (current.trim() ? current : draft));
        setFiles((current) => (current.length > 0 ? current : draftFiles));
        setPending(null);
        setWaitingAgent(false);
        return;
      }
      setPii(sent.pii?.message || '');
      setPending(null);
      setWaitingAgent(false);
      await messages.mutate();
    } finally {
      sendingRef.current = false;
    }
  };

  const openTalkLink = (url: string) => {
    setBrowserNotice('');
    if (!canOpenInAppBrowser(url)) {
      const opened = window.open(url, '_blank');
      if (opened) {
        opened.opener = null;
        return;
      }
      setBrowserNotice('別ウィンドウを開けませんでした。ポップアップを許可してから、もう一度開いてください。');
      return;
    }
    void openBrowserSurface(browserWindowRef.current, url)
      .then((opened) => {
        browserWindowRef.current = opened;
        if (!opened) {
          setBrowserNotice('別ウィンドウを開けませんでした。ポップアップを許可してから、もう一度開いてください。');
        }
      })
      .catch(() => {
        setBrowserNotice('別ウィンドウを開けませんでした。ポップアップを許可してから、もう一度開いてください。');
      });
  };

  const typing = activeMention(body, caret);
  const mentionChoices =
    typing && mentionClosed !== `${typing.start}:${typing.query}`
      ? filterMentions(targets, typing.query)
      : [];
  const mentionPick = mentionChoices[Math.min(mentionIndex, Math.max(mentionChoices.length - 1, 0))];

  useEffect(() => {
    setMentionIndex(0);
  }, [typing?.start, typing?.query]);

  const insertMention = (target: MentionTarget) => {
    if (!typing) return;
    const next = `${body.slice(0, typing.start)}@${target.label} ${body.slice(caret)}`;
    const pos = typing.start + target.label.length + 2;
    setBody(next);
    setCaret(pos);
    setMentionIndex(0);
    setMentionClosed(null);
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(pos, pos);
    });
  };

  const noteAction = (text: string) => {
    setActionNote(text);
    window.setTimeout(() => setActionNote((current) => (current === text ? '' : current)), 2500);
  };

  const quoteMessage = (message: TalkMessage) => {
    const quoted = quoteDraft(message);
    if (!quoted.trim()) {
      noteAction('引用できる本文がありません');
      return;
    }
    const block = `${quoted}\n\n`;
    setBody((current) => (current.trim() ? `${block}${current}` : block));
    setCaret(block.length);
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(block.length, block.length);
    });
  };

  const copyText = async (text: string, done: string) => {
    try {
      await navigator.clipboard.writeText(text);
      noteAction(done);
    } catch {
      noteAction('コピーできませんでした');
    }
  };

  const copyMessage = (message: TalkMessage) => {
    const text = messagePlain(message);
    if (!text) {
      noteAction('コピーできる本文がありません');
      return;
    }
    void copyText(text, 'コピーしました');
  };

  const copyMessageLink = (message: TalkMessage) => {
    void copyText(talkMessageUrl(roomId, message.id), 'リンクをコピーしました');
  };

  const toggleBookmark = async (message: TalkMessage) => {
    const saved = bookmarks.bookmarks.some((item) => item.messageId === message.id);
    const done = saved
      ? await actions.removeBookmark(message.id)
      : await actions.addBookmark(roomId, message.id);
    if (!done) return;
    await bookmarks.mutate();
    noteAction(saved ? 'ブックマークを外しました' : 'ブックマークに追加しました');
  };

  const forwardTo = async (target: TalkRoom) => {
    if (!forwarding || target.id === roomId) return;
    const text = [`${forwarding.authorName}さんの発言`, messagePlain(forwarding)].filter(Boolean).join('\n');
    const sent = await actions.send(target.id, { body: text, mentionIds: [] });
    if (!sent) return;
    setForwarding(null);
    noteAction(`「${target.name}」へ転送しました`);
  };

  return (
    <section className='flex min-w-0 flex-1 flex-col'>
      <div className='flex items-center gap-2 border-b border-solid-gray-420 px-3 py-2'>
        {renaming ? (
          <form
            className='flex min-w-0 flex-1 gap-2'
            onSubmit={(event) => {
              event.preventDefault();
              void (async () => {
                const renamed = await actions.renameRoom(roomId, nameDraft);
                if (!renamed) return;
                setRenaming(false);
                await roomState.mutate();
                onRenamed();
              })();
            }}
          >
            <input
              className='min-w-0 flex-1 rounded-8 border border-solid-gray-420 px-3 py-1'
              value={nameDraft}
              maxLength={80}
              aria-label='部屋の名前'
              autoFocus
              onChange={(event) => setNameDraft(event.target.value)}
            />
            <Button type='submit' variant='solid-fill' size='sm' disabled={actions.busy || !nameDraft.trim()}>
              保存
            </Button>
            <Button type='button' variant='text' size='sm' onClick={() => setRenaming(false)}>
              やめる
            </Button>
          </form>
        ) : (
          <h2 className='min-w-0 flex-1 truncate text-std-16B-170 text-solid-gray-900'>{room?.name || '部屋'}</h2>
        )}
        {!renaming && !linking && (
          <Button type='button' variant='text' size='sm' onClick={() => setMembersOpen(true)}>
            メンバー
          </Button>
        )}
        {canManage && bridgeEnabled && !renaming && !linking && (
          <Button
            type='button'
            variant='text'
            size='sm'
            onClick={() => {
              setBridgeDraft(room?.bridgeGateway || '');
              setLinking(true);
            }}
          >
            ほかのチャットとつなぐ
          </Button>
        )}
        {canManage && !renaming && !linking && (
          <Button
            type='button'
            variant='text'
            size='sm'
            onClick={() => {
              setNameDraft(room?.name || '');
              setRenaming(true);
            }}
          >
            名前を変更
          </Button>
        )}
        {canManage && !renaming && !linking && (
          <Button
            type='button'
            variant='text'
            size='sm'
            onClick={async () => {
              if (!window.confirm('この部屋を削除しますか？')) return;
              const done = await actions.deleteRoom(roomId);
              if (done) onDeleted();
            }}
          >
            削除
          </Button>
        )}
      </div>
      {linking && (
        <form
          className='flex flex-wrap items-center gap-2 border-b border-solid-gray-420 px-3 py-2'
          onSubmit={(event) => {
            event.preventDefault();
            void (async () => {
              const linked = await actions.setBridge(roomId, bridgeDraft);
              if (!linked) return;
              setLinking(false);
              await roomState.mutate();
            })();
          }}
        >
          <label className='text-dns-14N-130 text-solid-gray-700' htmlFor='talk-bridge-gateway'>
            接続先
          </label>
          <select
            id='talk-bridge-gateway'
            className='rounded-8 border border-solid-gray-420 px-2 py-1'
            value={bridgeDraft}
            onChange={(event) => setBridgeDraft(event.target.value)}
          >
            <option value=''>つながない</option>
            {bridgeGateways.map((gateway) => (
              <option key={gateway} value={gateway}>
                {gateway}
              </option>
            ))}
            {room?.bridgeGateway && !bridgeGateways.includes(room.bridgeGateway) && (
              <option value={room.bridgeGateway}>{room.bridgeGateway}</option>
            )}
          </select>
          <Button type='submit' variant='solid-fill' size='sm' disabled={actions.busy}>
            保存
          </Button>
          <Button type='button' variant='text' size='sm' onClick={() => setLinking(false)}>
            やめる
          </Button>
        </form>
      )}
      {room?.bridgeGateway && !linking && (
        <p className='border-b border-solid-gray-420 px-3 py-1 text-dns-14N-130 text-solid-gray-600'>
          つながっています: {room.bridgeGateway}
        </p>
      )}
      <div
        ref={scrollerRef}
        className='min-h-0 flex-1 overflow-y-auto px-4 py-3'
        onScroll={(event) => {
          const el = event.currentTarget;
          const diff = el.scrollHeight - (el.clientHeight + el.scrollTop);
          stickRef.current = diff <= 50;
        }}
      >
        <div ref={contentRef} className='space-y-3'>
        {messages.messages.map((message) => (
          <Message
            key={message.id}
            message={message}
            stamps={stamps}
            targets={targets}
            teams={teams}
            busy={actions.busy}
            onReact={async (stampId) => {
              await actions.react(roomId, message.id, stampId);
              await messages.mutate();
            }}
            onConfirm={async (payload) => {
              await actions.confirm(roomId, message.proposal as TalkProposal, payload);
              await messages.mutate();
            }}
            onCancel={async () => {
              if (!message.proposal) return;
              await actions.cancel(roomId, message.proposal.id);
              await messages.mutate();
            }}
            onDelete={async () => {
              if (!window.confirm('この発言を削除しますか？')) return;
              const done = await actions.deleteMessage(roomId, message.id);
              if (done) await messages.mutate();
            }}
            marked={message.id === focusMessageId}
            bookmarked={bookmarks.bookmarks.some((item) => item.messageId === message.id)}
            onQuote={() => quoteMessage(message)}
            onCopy={() => copyMessage(message)}
            onCopyLink={() => copyMessageLink(message)}
            onBookmark={() => void toggleBookmark(message)}
            onForward={() => setForwarding(message)}
            onOpen={openTalkLink}
            onPreview={setPreviewFile}
          />
        ))}
        {showPending && pending && (
          <article className='ml-auto w-fit max-w-[min(32rem,75%)]' aria-label='送信中の自分の発言'>
            <div className={`border border-green-600 bg-green-50 px-3 py-2 ${BUBBLE_RADIUS_MINE}`}>
              {pending.body && <MessageBody body={pending.body} targets={targets} onOpen={openTalkLink} />}
              {pending.files.length > 0 && (
                <ul className='m-0 mt-1 list-none p-0'>
                  {pending.files.map((name) => (
                    <li key={name} className='text-dns-14N-130 text-solid-gray-700'>
                      {name}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </article>
        )}
        </div>
      </div>
      {(typingLine || agentLine) && (
        <p className='px-4 py-1 text-dns-14N-130 text-solid-gray-600' role='status' aria-live='polite'>
          {[typingLine, agentLine].filter(Boolean).join('。')}
        </p>
      )}
      {browserNotice && (
        <p className='px-4 text-dns-14N-130 text-red-800' role='alert'>
          {browserNotice}
        </p>
      )}
      {actions.error && (
        <p className='px-4 text-dns-14N-130 text-red-800' role='alert'>
          {actions.error}
        </p>
      )}
      {actionNote && (
        <p className='px-4 text-dns-14N-130 text-solid-gray-700' role='status'>
          {actionNote}
        </p>
      )}
      <form
        className='shrink-0 border-t border-t-solid-gray-800 bg-white px-4 pb-2 pt-2'
        aria-labelledby='talk-input-heading'
        onSubmit={(event) => {
          event.preventDefault();
          void submit();
        }}
      >
        <h2 id='talk-input-heading' className='sr-only'>
          メッセージ
        </h2>
        <SupportText id='talk-input-submit-hint' className='mb-1'>
          {hint}
        </SupportText>
        <div className='flex w-full flex-col gap-2'>
          <div className='relative'>
            {mentionChoices.length > 0 && (
              <ul
                role='listbox'
                aria-label='メンション'
                className='absolute bottom-full z-20 mb-1 max-h-48 w-full overflow-y-auto rounded-8 border border-solid-gray-420 bg-white py-1 shadow-lg'
              >
                {mentionChoices.map((target, index) => (
                  <li key={target.id} role='presentation'>
                    <button
                      type='button'
                      role='option'
                      aria-selected={target.id === mentionPick?.id}
                      className={`block w-full px-3 py-1.5 text-left text-std-16N-170 ${
                        target.id === mentionPick?.id ? 'bg-blue-50 text-blue-900' : 'text-solid-gray-900'
                      }`}
                      onMouseDown={(event) => event.preventDefault()}
                      onMouseEnter={() => setMentionIndex(index)}
                      onClick={() => insertMention(target)}
                    >
                      @{target.label}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            <AutoResizeTextarea
              ref={textareaRef}
              id='talk-input'
              className='resize-none'
              rows={messages.messages.length === 0 ? 2 : 1}
              value={body}
              placeholder='メッセージ。@ でメンバーかエージェントを指定'
              aria-labelledby='talk-input-heading'
              aria-describedby='talk-input-submit-hint'
              onChange={(event) => {
                setBody(event.target.value);
                setCaret(event.target.selectionStart ?? event.target.value.length);
                setMentionClosed(null);
              }}
              onSelect={(event) => setCaret(event.currentTarget.selectionStart ?? 0)}
              onKeyDown={(event) => {
                if (mentionChoices.length > 0 && typing) {
                  if (event.key === 'ArrowDown') {
                    event.preventDefault();
                    setMentionIndex((index) => (index + 1) % mentionChoices.length);
                    return;
                  }
                  if (event.key === 'ArrowUp') {
                    event.preventDefault();
                    setMentionIndex((index) => (index - 1 + mentionChoices.length) % mentionChoices.length);
                    return;
                  }
                  if (event.key === 'Escape') {
                    event.preventDefault();
                    setMentionClosed(`${typing.start}:${typing.query}`);
                    return;
                  }
                  if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing && mentionPick) {
                    event.preventDefault();
                    insertMention(mentionPick);
                    return;
                  }
                }
                requestSubmitOnEnter(event);
              }}
            />
          </div>
          {pii && (
            <p className='text-dns-14N-130 text-orange-800' role='status'>
              {pii} 送信は止めず、ファイルの中身は置き換えていません。
            </p>
          )}
          {files.length > 0 && (
            <ul className='m-0 flex list-none flex-wrap gap-2 p-0'>
              {files.map((file) => (
                <li key={file.name} className='text-dns-14N-130 text-solid-gray-700'>
                  {file.name}
                </li>
              ))}
            </ul>
          )}
          <div className='flex w-full items-start gap-6'>
            <div className='flex min-w-0 flex-1 flex-wrap items-center gap-2'>
              <Button
                type='button'
                variant='outline'
                size='md'
                className='inline-flex shrink-0 items-center justify-center gap-1'
                onClick={() => fileInputRef.current?.click()}
              >
                <AttachmentIcon aria-hidden={true} className='shrink-0' />
                {files.length > 0 ? `ファイルを添付（${files.length}）` : 'ファイルを添付'}
              </Button>
              <input
                ref={fileInputRef}
                className='sr-only'
                type='file'
                multiple
                onChange={(event) => setFiles(Array.from(event.target.files ?? []))}
              />
              <StampMenu
                toolbar
                stamps={stamps}
                disabled={actions.busy}
                onPick={async (stampId) => {
                  const sent = await actions.send(roomId, {
                    stampId,
                    mentionIds: mentionIdsIn(body, targets),
                  });
                  if (!sent) return;
                  stickRef.current = true;
                  await messages.mutate();
                }}
              />
              {webSearchEnabled && (
                <Switch
                  className='flex shrink-0 items-center self-stretch'
                  checked={webSearchOn}
                  onSwitch={setWebSearchOn}
                  label={webSearchOn ? 'Web検索 On' : 'Web検索 Off'}
                  title='オンのとき、@エージェント への指示で Web を検索します'
                />
              )}
            </div>
            <Button
              type='submit'
              variant='solid-fill'
              size='md'
              disabled={actions.busy}
              className='relative z-10 ml-auto inline-flex min-w-36 shrink-0 items-center justify-center gap-1'
            >
              <SendIcon aria-hidden={true} className='shrink-0' />
              送信
            </Button>
          </div>
        </div>
      </form>
      {membersOpen && room && (
        <MembersDialog
          roomId={roomId}
          members={room.members ?? []}
          creatorId={room.creatorId}
          canManage={canManage}
          onClose={() => setMembersOpen(false)}
          onChanged={() => void roomState.mutate()}
        />
      )}
      <TalkFilePreview roomId={roomId} file={previewFile} onClose={() => setPreviewFile(null)} />
      {forwarding && (
        <ForwardDialog
          rooms={roomList.rooms.filter((item) => item.id !== roomId)}
          busy={actions.busy}
          hasFiles={forwarding.attachments.length > 0}
          onClose={() => setForwarding(null)}
          onPick={(target) => void forwardTo(target)}
        />
      )}
    </section>
  );
};

const MessageText = ({
  body,
  targets,
  onOpen,
  muted,
}: {
  body: string;
  targets: MentionTarget[];
  onOpen: (url: string) => void;
  muted?: boolean;
}) => (
  <p
    className={`whitespace-pre-wrap break-words ${
      muted ? 'text-dns-14N-130 text-solid-gray-700' : 'text-std-16N-170 text-solid-gray-900'
    }`}
  >
    {splitMentionText(body, targets).map((part, index) =>
      part.mention ? (
        <span key={index} className='font-bold text-blue-900'>
          {part.text}
        </span>
      ) : (
        <span key={index}>{linkNodes(part.text, String(index), onOpen)}</span>
      ),
    )}
  </p>
);

const MessageBody = ({
  body,
  targets,
  onOpen,
}: {
  body: string;
  targets: MentionTarget[];
  onOpen: (url: string) => void;
}) => {
  const quote = leadingQuote(body);
  if (!quote) return <MessageText body={body} targets={targets} onOpen={onOpen} />;
  return (
    <div>
      <blockquote className='mb-2 border-l-[3px] border-solid-gray-420 pl-2'>
        <MessageText body={quote.text} targets={targets} onOpen={onOpen} muted />
      </blockquote>
      {quote.rest && <MessageText body={quote.rest} targets={targets} onOpen={onOpen} />}
    </div>
  );
};

const menuItemClass = (focus: boolean, danger = false) =>
  `block w-full whitespace-nowrap px-3 py-1.5 text-left text-std-16N-170 ${
    danger ? 'text-error-1' : 'text-solid-gray-900'
  } ${focus ? 'bg-solid-gray-50' : 'bg-white'}`;

const MessageMenu = ({
  mine,
  bookmarked,
  onQuote,
  onCopy,
  onCopyLink,
  onBookmark,
  onForward,
  onDelete,
}: {
  mine: boolean;
  bookmarked: boolean;
  onQuote: () => void;
  onCopy: () => void;
  onCopyLink: () => void;
  onBookmark: () => void;
  onForward: () => void;
  onDelete: () => void;
}) => (
  <Menu as='div' className={`absolute top-0 z-10 ${mine ? 'right-full' : 'left-full'}`}>
    <MenuButton
      type='button'
      aria-label='発言の操作'
      className='pointer-events-none inline-flex size-7 items-center justify-center rounded-full border border-solid-gray-420 bg-white text-solid-gray-700 opacity-0 shadow-sm group-hover:pointer-events-auto group-hover:opacity-100 group-focus-within:pointer-events-auto group-focus-within:opacity-100 focus-visible:opacity-100 data-open:pointer-events-auto data-open:opacity-100 [@media(hover:none)]:pointer-events-auto [@media(hover:none)]:opacity-100'
    >
      <svg className='size-5' viewBox='0 -960 960 960' aria-hidden={true}>
        <path d='M480-360 280-560h400L480-360Z' fill='currentColor' />
      </svg>
    </MenuButton>
    <MenuItems
      modal={false}
      anchor={mine ? 'bottom end' : 'bottom start'}
      className='z-50 w-52 rounded-8 border border-solid-gray-420 bg-white py-1 shadow-lg [--anchor-gap:4px] focus:outline-hidden'
    >
      <MenuItem>
        {({ focus }) => (
          <button type='button' className={menuItemClass(focus)} onClick={onQuote}>
            引用
          </button>
        )}
      </MenuItem>
      <MenuItem>
        {({ focus }) => (
          <button type='button' className={menuItemClass(focus)} onClick={onCopy}>
            コピー
          </button>
        )}
      </MenuItem>
      <MenuItem>
        {({ focus }) => (
          <button type='button' className={menuItemClass(focus)} onClick={onForward}>
            転送
          </button>
        )}
      </MenuItem>
      <MenuItem>
        {({ focus }) => (
          <button type='button' className={menuItemClass(focus)} onClick={onBookmark}>
            {bookmarked ? 'ブックマークを外す' : 'ブックマークに追加'}
          </button>
        )}
      </MenuItem>
      <MenuItem>
        {({ focus }) => (
          <button type='button' className={menuItemClass(focus)} onClick={onCopyLink}>
            リンクをコピー
          </button>
        )}
      </MenuItem>
      {mine && (
        <MenuItem>
          {({ focus }) => (
            <button type='button' className={`${menuItemClass(focus, true)} border-t border-solid-gray-420`} onClick={onDelete}>
              メッセージを削除
            </button>
          )}
        </MenuItem>
      )}
    </MenuItems>
  </Menu>
);

const Message = ({
  message,
  stamps,
  targets,
  teams,
  busy,
  marked,
  bookmarked,
  onReact,
  onConfirm,
  onCancel,
  onDelete,
  onQuote,
  onCopy,
  onCopyLink,
  onBookmark,
  onForward,
  onOpen,
  onPreview,
}: {
  message: TalkMessage;
  stamps: TalkStamp[];
  targets: MentionTarget[];
  teams: { teamId: string; teamName: string }[];
  busy: boolean;
  marked: boolean;
  bookmarked: boolean;
  onReact: (stampId: string) => Promise<void>;
  onConfirm: (payload: Record<string, unknown>) => Promise<void>;
  onCancel: () => Promise<void>;
  onDelete: () => Promise<void>;
  onQuote: () => void;
  onCopy: () => void;
  onCopyLink: () => void;
  onBookmark: () => void;
  onForward: () => void;
  onOpen: (url: string) => void;
  onPreview: (file: TalkAttachment) => void;
}) => {
  if (message.deleted) {
    return (
      <p id={`talk-msg-${message.id}`} className='py-1 text-center text-dns-14N-130 text-solid-gray-500'>
        削除しました
      </p>
    );
  }
  if (message.kind === 'system') {
    return (
      <p
        id={`talk-msg-${message.id}`}
        className='mx-auto max-w-[32rem] py-1 text-center text-dns-14N-130 text-solid-gray-600'
      >
        {message.body}
      </p>
    );
  }
  const written = new Set(mentionIdsIn(message.body, targets));
  const missing = message.mentions.filter((id) => !written.has(id));
  const mine = Boolean(message.mine);
  const agent = message.kind === 'agent';
  const wide = Boolean(message.proposal);
  const tone = mine
    ? 'border-green-600 bg-green-50'
    : agent
      ? 'border-solid-gray-420 bg-blue-50'
      : 'border-solid-gray-420 bg-white';
  return (
    <article
      id={`talk-msg-${message.id}`}
      className={`group relative hover:z-10 focus-within:z-10 ${marked ? 'rounded-8 ring-2 ring-yellow-300' : ''} ${
        wide ? 'w-full max-w-[min(42rem,90%)]' : 'w-fit max-w-[min(32rem,75%)]'
      } ${mine ? 'ml-auto' : ''}`}
    >
      {!mine && (
        <p className='mb-1 ml-11 text-dns-14N-130 text-solid-gray-600'>
          {message.authorName}
          {message.bridged && <span className='ml-2 text-solid-gray-500'>ほかのチャット</span>}
        </p>
      )}
      <div className='flex items-start gap-2'>
        {!mine && <TalkAvatar name={message.authorName} userId={message.authorId} agent={agent} />}
        <div
          className={`relative min-w-0 border px-3 py-2 ${wide ? 'w-full flex-1' : 'w-fit max-w-full'} ${tone} ${
            mine ? BUBBLE_RADIUS_MINE : BUBBLE_RADIUS_OTHER
          }`}
        >
          {!mine && (
            <span
              aria-hidden={true}
              className={`absolute -left-1.5 top-3 size-3 rotate-45 border-b border-l ${tone}`}
            />
          )}
          {missing.length > 0 && (
            <p className='text-std-16N-170 font-bold text-blue-900'>
              {missing.map((id) => `@${targets.find((target) => target.id === id)?.label || id}`).join(' ')}
            </p>
          )}
          {message.kind === 'stamp' ? (
            <figure>
              <StampImage id={message.stampId} className='h-24 w-24' />
              <figcaption className='text-dns-14N-130 text-solid-gray-700'>{message.stampLabel}</figcaption>
            </figure>
          ) : (
            <MessageBody body={message.body} targets={targets} onOpen={onOpen} />
          )}
          <MessageMenu
            mine={mine}
            bookmarked={bookmarked}
            onQuote={onQuote}
            onCopy={onCopy}
            onCopyLink={onCopyLink}
            onBookmark={onBookmark}
            onForward={onForward}
            onDelete={() => void onDelete()}
          />
          {message.attachments.length > 0 && (
            <ul className='mt-1'>
              {message.attachments.map((file) => (
                <li key={file.id}>
                  <button
                    type='button'
                    className='text-dns-14N-130 text-blue-900 underline'
                    onClick={() => onPreview(file)}
                  >
                    {file.filename}
                  </button>
                </li>
              ))}
            </ul>
          )}
          {message.proposal && (
            <ProposalCard
              proposal={message.proposal}
              teams={teams}
              busy={busy}
              onConfirm={onConfirm}
              onCancel={onCancel}
            />
          )}
        </div>
      </div>
      <div className={`mt-1 flex flex-wrap items-center gap-2 ${mine ? 'justify-end' : 'ml-11'}`}>
        {reactionCounts(message.reactions).map((reaction) => {
          const label = stamps.find((stamp) => stamp.id === reaction.stampId)?.label || reaction.stampId;
          return (
            <span key={reaction.stampId} className='inline-flex items-center gap-0.5' title={label}>
              <StampImage id={reaction.stampId} className='block h-8 w-8' />
              {reaction.count > 1 && <span className='text-dns-14N-130 text-solid-gray-700'>{reaction.count}</span>}
            </span>
          );
        })}
        <StampMenu stamps={stamps} disabled={busy} onPick={(stampId) => void onReact(stampId)} />
      </div>
    </article>
  );
};

const ProposalCard = ({
  proposal,
  teams,
  busy,
  onConfirm,
  onCancel,
}: {
  proposal: TalkProposal;
  teams: { teamId: string; teamName: string }[];
  busy: boolean;
  onConfirm: (payload: Record<string, unknown>) => Promise<void>;
  onCancel: () => Promise<void>;
}) => {
  const [payload, setPayload] = useState<Record<string, unknown>>(proposal.payload);
  const pending = proposal.status === 'pending';
  const set = (key: string, value: unknown) => setPayload((current) => ({ ...current, [key]: value }));
  const dates = Array.isArray(payload.dates) ? (payload.dates as string[]).join('\n') : '';
  const fields = payload.fields && typeof payload.fields === 'object' ? (payload.fields as Record<string, string>) : {};
  const fieldText = Object.entries(fields)
    .map(([key, value]) => `${key}: ${value}`)
    .join('\n');
  return (
    <div className='mt-2 rounded-8 border border-blue-900 bg-white p-3'>
      <p className='text-std-16B-170 text-solid-gray-900'>{KIND_LABEL[proposal.kind]}</p>
      {!pending && (
        <p className='text-dns-14N-130 text-solid-gray-700'>
          {proposal.status === 'done' ? proposal.summary || '登録しました' : '取り消しました'}
        </p>
      )}
      {pending && proposal.kind === 'chosei_event' && (
        <div className='mt-2 space-y-2'>
          <input className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.title || '')} onChange={(event) => set('title', event.target.value)} aria-label='件名' />
          <textarea className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.description || '')} onChange={(event) => set('description', event.target.value)} aria-label='説明' />
          <textarea className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={dates} aria-label='候補日' onChange={(event) => set('dates', event.target.value.split('\n').map((line) => line.trim()).filter(Boolean))} />
        </div>
      )}
      {pending && proposal.kind === 'ledger_row' && (
        <div className='mt-2 space-y-2'>
          <input className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.ledgerId || '')} onChange={(event) => set('ledgerId', event.target.value)} aria-label='台帳 ID' />
          <textarea
            className='w-full rounded-8 border border-solid-gray-420 px-2 py-1'
            value={fieldText}
            aria-label='項目'
            onChange={(event) => {
              const next: Record<string, string> = {};
              for (const line of event.target.value.split('\n')) {
                const index = line.indexOf(':');
                if (index > 0) next[line.slice(0, index).trim()] = line.slice(index + 1).trim();
              }
              set('fields', next);
            }}
          />
        </div>
      )}
      {pending && proposal.kind === 'task_issue' && (
        <div className='mt-2 space-y-2'>
          <select className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.teamId || '')} aria-label='チーム' onChange={(event) => set('teamId', event.target.value)}>
            <option value=''>チームを選ぶ</option>
            {teams.map((team) => (
              <option key={team.teamId} value={team.teamId}>
                {team.teamName}
              </option>
            ))}
          </select>
          <input className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.title || '')} onChange={(event) => set('title', event.target.value)} aria-label='件名' />
          <textarea className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.body || '')} onChange={(event) => set('body', event.target.value)} aria-label='本文' />
        </div>
      )}
      {pending && proposal.kind === 'notebook_source' && (
        <div className='mt-2 space-y-2'>
          <input className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.title || '')} onChange={(event) => set('title', event.target.value)} aria-label='題名' />
          <input className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.filename || '')} onChange={(event) => set('filename', event.target.value)} aria-label='ファイル名' />
          <textarea className='w-full rounded-8 border border-solid-gray-420 px-2 py-1' value={String(payload.text || '')} onChange={(event) => set('text', event.target.value)} aria-label='本文' />
        </div>
      )}
      {pending && (
        <div className='mt-2 flex gap-2'>
          <Button type='button' variant='solid-fill' size='sm' disabled={busy} onClick={() => void onConfirm(payload)}>
            登録する
          </Button>
          <Button type='button' variant='outline' size='sm' disabled={busy} onClick={() => void onCancel()}>
            やめる
          </Button>
        </div>
      )}
    </div>
  );
};

const CreateRoom = ({
  busy,
  error,
  onClose,
  onCreate,
}: {
  busy: boolean;
  error: string;
  onClose: () => void;
  onCreate: (name: string, memberIds: { userId: string; displayName: string }[]) => Promise<void>;
}) => {
  const directory = useTalkDirectory(true);
  const [name, setName] = useState('');
  const [picked, setPicked] = useState<string[]>([]);
  const members = useMemo(
    () => directory.members.filter((member) => picked.includes(member.userId)),
    [directory.members, picked],
  );
  return (
    <div className='absolute inset-0 z-20 flex items-start justify-center bg-black/30 p-6' role='dialog' aria-label='部屋を作る'>
      <form
        className='w-full max-w-lg rounded-8 bg-white p-4'
        onSubmit={(event) => {
          event.preventDefault();
          void onCreate(name, members);
        }}
      >
        <h2 className='text-std-16B-170 text-solid-gray-900'>部屋を作る</h2>
        <label htmlFor='talk-room-name' className='mt-3 block text-std-16N-170 text-solid-gray-900'>
          部屋の名前
        </label>
        <input
          id='talk-room-name'
          className='mt-1 w-full rounded-8 border border-solid-gray-420 px-3 py-2'
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
        <p id='talk-room-members-hint' className='mt-3 text-std-16N-170 text-solid-gray-900'>
          参加する人
        </p>
        <p className='text-dns-14N-130 text-solid-gray-700'>
          チェックした人が、この部屋を見られます。自分は最初から参加します。あとから追加もできます。
        </p>
        <ul className='mt-2 max-h-60 overflow-y-auto' aria-describedby='talk-room-members-hint'>
          {directory.members.map((member) => (
            <li key={member.userId}>
              <label className='flex items-center gap-2 py-1 text-std-16N-170'>
                <input
                  type='checkbox'
                  checked={picked.includes(member.userId)}
                  onChange={() =>
                    setPicked((current) =>
                      current.includes(member.userId)
                        ? current.filter((id) => id !== member.userId)
                        : [...current, member.userId],
                    )
                  }
                />
                {member.displayName}
              </label>
            </li>
          ))}
        </ul>
        {error && <p className='mt-2 text-dns-14N-130 text-red-800'>{error}</p>}
        <div className='mt-3 flex gap-2'>
          <Button type='submit' variant='solid-fill' size='sm' disabled={busy}>
            作る
          </Button>
          <Button type='button' variant='outline' size='sm' onClick={onClose}>
            閉じる
          </Button>
        </div>
      </form>
    </div>
  );
};

const BookmarkDialog = ({
  bookmarks,
  busy,
  onClose,
  onOpen,
  onRemove,
}: {
  bookmarks: TalkBookmark[];
  busy: boolean;
  onClose: () => void;
  onOpen: (item: TalkBookmark) => void;
  onRemove: (messageId: string) => void;
}) => (
  <div className='absolute inset-0 z-20 flex items-start justify-center bg-black/30 p-6' role='dialog' aria-label='ブックマーク'>
    <div className='w-full max-w-lg rounded-8 border border-solid-gray-420 bg-white p-4'>
      <p className='text-std-16B-170 text-solid-gray-900'>ブックマーク</p>
      {bookmarks.length === 0 ? (
        <p className='mt-3 text-std-16N-170 text-solid-gray-700'>ブックマークはまだありません。</p>
      ) : (
        <ul className='mt-3 max-h-80 overflow-y-auto'>
          {bookmarks.map((item) => (
            <li key={item.messageId} className='flex items-start gap-2 border-b border-solid-gray-420 py-2'>
              <button type='button' className='min-w-0 flex-1 text-left' onClick={() => onOpen(item)}>
                <span className='block truncate text-dns-14N-130 text-solid-gray-600'>
                  {item.roomName} · {item.authorName}
                </span>
                <span className='block truncate text-std-16N-170 text-solid-gray-900'>{item.preview}</span>
              </button>
              <button
                type='button'
                className='shrink-0 px-2 py-1 text-dns-14N-130 text-solid-gray-700 hover:underline disabled:opacity-50'
                disabled={busy}
                onClick={() => onRemove(item.messageId)}
              >
                外す
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className='mt-3'>
        <Button type='button' variant='outline' size='sm' onClick={onClose}>
          閉じる
        </Button>
      </div>
    </div>
  </div>
);

const ForwardDialog = ({
  rooms,
  busy,
  hasFiles,
  onClose,
  onPick,
}: {
  rooms: TalkRoom[];
  busy: boolean;
  hasFiles: boolean;
  onClose: () => void;
  onPick: (room: TalkRoom) => void;
}) => (
  <div className='absolute inset-0 z-20 flex items-start justify-center bg-black/30 p-6' role='dialog' aria-label='転送'>
    <div className='w-full max-w-md rounded-8 border border-solid-gray-420 bg-white p-4'>
      <p className='text-std-16B-170 text-solid-gray-900'>転送先の部屋</p>
      {hasFiles && (
        <p className='mt-2 text-dns-14N-130 text-solid-gray-700'>添付ファイルそのものは送らず、ファイル名だけを添えます。</p>
      )}
      {rooms.length === 0 ? (
        <p className='mt-3 text-std-16N-170 text-solid-gray-700'>ほかの部屋がありません。</p>
      ) : (
        <ul className='mt-3 max-h-64 overflow-y-auto'>
          {rooms.map((room) => (
            <li key={room.id}>
              <button
                type='button'
                className='block w-full rounded-8 px-3 py-2 text-left text-std-16N-170 text-solid-gray-900 hover:bg-solid-gray-50 disabled:opacity-50'
                disabled={busy}
                onClick={() => onPick(room)}
              >
                {room.name}
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className='mt-3'>
        <Button type='button' variant='outline' size='sm' onClick={onClose}>
          閉じる
        </Button>
      </div>
    </div>
  </div>
);

const MembersDialog = ({
  roomId,
  members,
  creatorId,
  canManage,
  onClose,
  onChanged,
}: {
  roomId: string;
  members: { userId: string; displayName: string }[];
  creatorId: string;
  canManage: boolean;
  onClose: () => void;
  onChanged: () => void;
}) => {
  const directory = useTalkDirectory(true);
  const actions = useTalkActions();
  const [userId, setUserId] = useState('');
  const existing = new Set(members.map((member) => member.userId));
  return (
    <div className='absolute inset-0 z-20 flex items-start justify-center bg-black/30 p-6' role='dialog' aria-label='メンバー'>
      <div className='w-full max-w-lg rounded-8 bg-white p-4'>
        <h2 className='text-std-16B-170 text-solid-gray-900'>メンバー</h2>
        <ul className='mt-2'>
          {members.map((member) => (
            <li key={member.userId} className='flex items-center justify-between py-1'>
              <span>{member.displayName}</span>
              {canManage && member.userId !== creatorId && (
                <Button
                  type='button'
                  variant='text'
                  size='sm'
                  onClick={async () => {
                    const done = await actions.removeMember(roomId, member.userId);
                    if (done) onChanged();
                  }}
                >
                  外す
                </Button>
              )}
            </li>
          ))}
        </ul>
        {canManage && (
          <div className='mt-3 flex gap-2'>
            <select className='min-w-0 flex-1 rounded-8 border border-solid-gray-420 px-2 py-1' value={userId} aria-label='追加するメンバー' onChange={(event) => setUserId(event.target.value)}>
              <option value=''>メンバーを選ぶ</option>
              {directory.members
                .filter((member) => !existing.has(member.userId))
                .map((member) => (
                  <option key={member.userId} value={member.userId}>
                    {member.displayName}
                  </option>
                ))}
            </select>
            <Button
              type='button'
              variant='solid-fill'
              size='sm'
              disabled={!userId || actions.busy}
              onClick={async () => {
                const person = directory.members.find((member) => member.userId === userId);
                const done = await actions.addMember(roomId, userId, person?.displayName || userId);
                if (done) {
                  setUserId('');
                  onChanged();
                }
              }}
            >
              追加
            </Button>
          </div>
        )}
        {actions.error && <p className='mt-2 text-dns-14N-130 text-red-800'>{actions.error}</p>}
        <div className='mt-3'>
          <Button type='button' variant='outline' size='sm' onClick={onClose}>
            閉じる
          </Button>
        </div>
      </div>
    </div>
  );
};
