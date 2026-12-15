import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { PageTitle } from '@/components/PageTitle';
import { Button } from '@/components/ui/dads/Button';
import { useRegisteredAppMeta } from '@/features/exapp/hooks/useRegisteredAppMeta';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { MAIL_EXAPP_ID } from '@/layout/navItems';
import * as fileApi from '@/lib/fileApi';
import type { PiiHit } from '@/lib/fetcher';
import { fileObjectKeyFromUrl } from '@/lib/fileUrl';
import { openBrowserSurface } from '@/open-genai/browser/browserWindow';
import { ComposeIcon, FolderIcon, MailChatIcon, MailboxPanelIcon, folderKind } from './icons';
import type { AccountInput, AttachmentMode, ChatTurn, MailAccount, MailDraft, MailMessage, MailSecurity } from './types';
import {
  useMailAccounts,
  useMailActions,
  useMailConfig,
  useMailFolders,
  useMailList,
  useMailMessage,
} from './useMail';

const MAIL_URL = /https?:\/\/[^\s<>"']+/g;

const renderMailText = (text: string, onOpen: (url: string) => void): ReactNode[] => {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(MAIL_URL)) {
    const raw = match[0];
    const start = match.index ?? 0;
    const href = raw.replace(/[.,);:]+$/, '');
    const trailing = raw.slice(href.length);
    if (start > last) nodes.push(text.slice(last, start));
    nodes.push(
      <button
        key={`${start}-${href}`}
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

const fieldClass =
  'h-10 w-full rounded-8 border border-solid-gray-420 bg-white px-3 text-std-16N-170 text-solid-gray-900';

const SUGGESTIONS = [
  {
    label: '要約する',
    text: 'このメールを3〜6行で要約してください。用件、依頼、期限が分かれば書いてください。',
  },
  {
    label: '日本語に翻訳',
    text: 'このメールを日本語に翻訳してください。解説は足さないでください。',
  },
  {
    label: '返信案を書く',
    text: 'このメールへの返信案を書いてください。丁寧に、短く、署名は入れないでください。',
  },
];

const gmailPreset = (): AccountInput => ({
  label: '',
  email: '',
  username: '',
  password: '',
  imapHost: 'imap.gmail.com',
  imapPort: 993,
  imapSecurity: 'ssl',
  smtpHost: 'smtp.gmail.com',
  smtpPort: 587,
  smtpSecurity: 'starttls',
  attachmentMode: 'file',
});

const outlookPreset = (): AccountInput => ({
  ...gmailPreset(),
  imapHost: 'outlook.office365.com',
  smtpHost: 'smtp.office365.com',
});

const formatWhen = (value: string): string => {
  if (!value) return '';
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return value;
  return date.toLocaleString('ja-JP', {
    timeZone: 'Asia/Tokyo',
    month: 'numeric',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
};

const addressList = (value: string): string[] => {
  const found = value.match(/[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}/gi) ?? [];
  return [...new Set(found)];
};

const withoutSelf = (emails: string[], self: string): string[] => {
  const mine = self.trim().toLowerCase();
  return emails.filter((item) => item.toLowerCase() !== mine);
};

const quoted = (message: MailMessage): string => {
  const body = message.text || '（本文なし）';
  const lines = body.split('\n').slice(0, 80).map((line) => `> ${line}`);
  return `\n\n${message.from || '差出人'} さんのメール:\n${lines.join('\n')}`;
};

const remoteBrowserCanOpen = (url: string): boolean => {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    if (parsed.port && parsed.port !== '80' && parsed.port !== '443') return false;
    const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
    if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal')) {
      return false;
    }
    if (host === '::1' || host.startsWith('127.') || host.startsWith('10.') || host.startsWith('192.168.') || host.startsWith('169.254.')) {
      return false;
    }
    const parts = host.split('.').map((part) => Number(part));
    if (parts.length === 4 && parts.every((part) => Number.isInteger(part) && part >= 0 && part <= 255)) {
      const second = parts[1] ?? 0;
      if (parts[0] === 172 && second >= 16 && second <= 31) return false;
    }
    return true;
  } catch {
    return false;
  }
};

const emptyDraft = (): MailDraft => ({
  to: '',
  cc: '',
  bcc: '',
  subject: '',
  body: '',
});

type Pane = 'list' | 'read';

const wideEnough = (query: string): boolean =>
  typeof window !== 'undefined' && typeof window.matchMedia === 'function' && window.matchMedia(query).matches;

const railButton = (selected: boolean): string =>
  `flex size-11 shrink-0 items-center justify-center rounded-8 focus-visible:outline-4 focus-visible:outline-black ${
    selected ? 'bg-blue-50 text-blue-900' : 'text-solid-gray-700 hover:bg-solid-gray-50'
  }`;

export const MailPage = () => {
  const { documentTitle, title, description } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    MAIL_EXAPP_ID,
    'メール',
  );
  const { config, isLoading: configLoading, unavailable } = useMailConfig();
  const enabled = config?.enabled === true && !unavailable;
  const accountsState = useMailAccounts(enabled);
  const actions = useMailActions();
  const [accountId, setAccountId] = useState('');
  const [folder, setFolder] = useState('INBOX');
  const [uid, setUid] = useState('');
  const [query, setQuery] = useState('');
  const [appliedQuery, setAppliedQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const [pane, setPane] = useState<Pane>('list');
  const [foldersOpen, setFoldersOpen] = useState(() => wideEnough('(min-width: 768px)'));
  const [chatOpen, setChatOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const [editing, setEditing] = useState<MailAccount | null>(null);
  const [compose, setCompose] = useState<MailDraft | null>(null);
  const [chatInput, setChatInput] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [showText, setShowText] = useState(true);
  const [browserNotice, setBrowserNotice] = useState('');
  const [reloading, setReloading] = useState(false);
  const [accountMenu, setAccountMenu] = useState(false);
  const browserWindowRef = useRef<Window | null>(null);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);

  const account = accountsState.accounts.find((item) => item.id === accountId) ?? null;
  const foldersState = useMailFolders(account?.id ?? '');
  const listState = useMailList(account?.id ?? '', folder, appliedQuery, offset);
  const messageState = useMailMessage(account?.id ?? '', folder, uid);

  useEffect(() => {
    if (!accountsState.accounts.length) {
      setAccountId('');
      return;
    }
    if (!accountsState.accounts.some((item) => item.id === accountId)) {
      setAccountId(accountsState.accounts[0].id);
    }
  }, [accountsState.accounts, accountId]);

  useEffect(() => {
    setTurns([]);
    setChatInput('');
  }, [accountId, folder, uid]);

  const chatKey = `${accountId}:${folder}:${uid}`;
  const savedTurns = useMemo(() => turns, [turns, chatKey]);

  useEffect(() => {
    if (!accountMenu) return;
    const close = (event: MouseEvent) => {
      if (!accountMenuRef.current?.contains(event.target as Node)) setAccountMenu(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [accountMenu]);

  const chooseAccount = (id: string) => {
    setAccountId(id);
    setFolder('INBOX');
    setUid('');
    setOffset(0);
    setPane('list');
    setAccountMenu(false);
  };

  const openMailLink = (url: string) => {
    setBrowserNotice('');
    if (!remoteBrowserCanOpen(url)) {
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

  const reloadMailbox = async () => {
    if (reloading || !account) return;
    setReloading(true);
    try {
      await foldersState.mutate();
      await listState.mutate();
      if (uid) await messageState.mutate();
    } finally {
      setReloading(false);
    }
  };

  const openMessage = (next: string) => {
    setUid(next);
    setPane('read');
    setShowText(true);
  };

  const changeFolder = (name: string) => {
    setFolder(name);
    setUid('');
    setOffset(0);
    setPane('list');
    if (!wideEnough('(min-width: 768px)')) setFoldersOpen(false);
  };

  const ask = async (text: string) => {
    if (!account || !text.trim()) return;
    const history = [...savedTurns, { role: 'user' as const, content: text.trim() }];
    setTurns(history);
    setChatInput('');
    const answer = await actions.ask(
      account.id,
      uid ? folder : '',
      uid,
      history,
      compose,
    );
    if (answer) {
      setTurns([...history, { role: 'assistant', content: answer }]);
    }
  };

  const useReply = (text: string) => {
    if (compose) {
      setCompose({ ...compose, body: text });
      return;
    }
    const message = messageState.message;
    if (!message || !account) return;
    const from = addressList(message.from)[0] ?? '';
    setCompose({
      to: from,
      cc: '',
      bcc: '',
      subject: message.subject.startsWith('Re:') ? message.subject : `Re: ${message.subject}`,
      body: text,
      inReplyTo: message.messageId,
      references: [message.references, message.messageId].filter(Boolean).join(' '),
    });
  };

  return (
    <div className='relative flex h-[calc(100dvh-var(--header-height))] min-h-0 flex-col bg-white'>
      <PageTitle title={documentTitle} />
      <header className='flex shrink-0 flex-wrap items-center gap-2 border-b border-solid-gray-420 px-3 py-2'>
        <h1 className='text-std-16B-170 text-solid-gray-900'>{title || 'メール'}</h1>
        {description && (
          <p className='hidden min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600 lg:block'>
            {description}
          </p>
        )}
        {enabled && accountsState.accounts.length > 0 && (
          <div className='relative' ref={accountMenuRef}>
            <button
              type='button'
              className={fieldClass + ' max-w-56 truncate text-left'}
              aria-haspopup='menu'
              aria-expanded={accountMenu}
              aria-label='アカウント'
              onClick={() => setAccountMenu((open) => !open)}
            >
              {account?.label || account?.email || 'アカウント'}
            </button>
            {accountMenu && (
              <div role='menu' className='absolute right-0 z-30 mt-1 w-56 rounded-8 border border-solid-gray-420 bg-white py-1 shadow-2'>
                {accountsState.accounts.map((item) => (
                  <button
                    key={item.id}
                    type='button'
                    role='menuitem'
                    className={`block w-full truncate px-3 py-2 text-left text-std-16N-170 ${
                      item.id === accountId ? 'bg-blue-50 text-blue-900' : 'text-solid-gray-900 hover:bg-solid-gray-50'
                    }`}
                    onClick={() => chooseAccount(item.id)}
                  >
                    {item.label || item.email}
                  </button>
                ))}
                <div className='my-1 border-t border-solid-gray-420' />
                <button
                  type='button'
                  role='menuitem'
                  className='block w-full px-3 py-2 text-left text-std-16N-170 text-solid-gray-900 hover:bg-solid-gray-50'
                  onClick={() => {
                    setEditing(null);
                    setAccountOpen(true);
                    setAccountMenu(false);
                  }}
                >
                  追加
                </button>
                {account && (
                  <button
                    type='button'
                    role='menuitem'
                    className='block w-full px-3 py-2 text-left text-std-16N-170 text-solid-gray-900 hover:bg-solid-gray-50'
                    onClick={() => {
                      setEditing(account);
                      setAccountOpen(true);
                      setAccountMenu(false);
                    }}
                  >
                    編集
                  </button>
                )}
              </div>
            )}
          </div>
        )}
      </header>

      {(configLoading || (enabled && accountsState.isLoading)) && (
        <p className='px-4 py-3 text-std-16N-170 text-solid-gray-700'>読み込んでいます…</p>
      )}

      {(unavailable || (!configLoading && config?.enabled === false)) && (
        <div className='m-4 rounded-8 border border-solid-gray-420 bg-solid-gray-50 px-4 py-4' role='status'>
          <p className='text-std-16B-150 text-solid-gray-900'>メールは現在利用できません</p>
          <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
            {config?.error || 'profile mail で起動してください。'}
          </p>
          <pre className='mt-3 overflow-x-auto rounded-4 bg-white p-3 text-dns-14N-130 text-solid-gray-800'>
            docker compose --profile mail up -d --build{'\n'}# または .env に COMPOSE_PROFILES=mail
          </pre>
        </div>
      )}

      {enabled && !accountsState.isLoading && accountsState.accounts.length === 0 && (
        <div className='m-4 rounded-8 border border-solid-gray-420 bg-solid-gray-50 px-4 py-4'>
          <p className='text-std-16B-150 text-solid-gray-900'>メールアカウントがありません</p>
          <p className='mt-2 text-std-16N-170 text-solid-gray-700'>
            IMAP と SMTP の接続先を登録すると、受信トレイを開けます。Google Workspace ではアプリパスワードを使います。
          </p>
          <Button type='button' size='sm' variant='solid-fill' className='mt-3' onClick={() => setAccountOpen(true)}>
            アカウントを追加
          </Button>
        </div>
      )}

      {enabled && account && (
        <div className='relative flex min-h-0 flex-1'>
          <nav
            aria-label='メールボックス'
            className={`${
              foldersOpen
                ? 'absolute inset-y-0 left-0 z-20 w-56 shadow-2 md:static md:z-auto md:shadow-none'
                : 'w-12'
            } flex min-h-0 shrink-0 flex-col border-r border-solid-gray-420 bg-white`}
          >
            <div className={foldersOpen ? 'border-b border-solid-gray-420 p-2' : 'flex justify-center py-1'}>
              <button
                type='button'
                className={
                  foldersOpen
                    ? 'flex h-10 w-full items-center justify-center gap-2 rounded-8 bg-blue-900 text-std-16B-170 text-white hover:opacity-90'
                    : railButton(false)
                }
                aria-label='作成'
                title='作成'
                onClick={() => setCompose(emptyDraft())}
              >
                <ComposeIcon className='size-6 shrink-0' />
                {foldersOpen && <span>作成</span>}
              </button>
            </div>
            <div className={`flex items-center ${foldersOpen ? 'gap-1 border-b border-solid-gray-420 px-1 py-1' : 'justify-center py-1'}`}>
              <button
                type='button'
                className={railButton(foldersOpen)}
                aria-pressed={foldersOpen}
                aria-label={foldersOpen ? 'メールボックスを閉じる' : 'メールボックスを開く'}
                title={foldersOpen ? 'メールボックスを閉じる' : 'メールボックスを開く'}
                onClick={() => setFoldersOpen((open) => !open)}
              >
                <MailboxPanelIcon className='size-6' />
              </button>
              {foldersOpen && (
                <>
                  <span className='min-w-0 flex-1 truncate text-std-16B-170 text-solid-gray-900'>メールボックス</span>
                  <Button type='button' size='xs' variant='text' onClick={() => setFoldersOpen(false)}>
                    閉じる
                  </Button>
                </>
              )}
            </div>
            <div className={`min-h-0 flex-1 overflow-y-auto ${foldersOpen ? 'p-1' : 'flex flex-col items-center gap-1 py-1'}`}>
              {foldersState.folders.map((item) => {
                const selected = item.name === folder;
                return (
                  <button
                    key={item.name}
                    type='button'
                    aria-label={item.label}
                    aria-current={selected ? 'page' : undefined}
                    title={item.label}
                    className={
                      foldersOpen
                        ? `flex w-full items-center gap-2 rounded-6 px-2 py-1.5 text-left text-std-16N-170 focus-visible:outline-4 focus-visible:outline-black ${
                            selected ? 'bg-blue-100 text-blue-900' : 'text-solid-gray-800 hover:bg-solid-gray-50'
                          }`
                        : railButton(selected)
                    }
                    onClick={() => changeFolder(item.name)}
                  >
                    <FolderIcon kind={folderKind(item)} className='size-6 shrink-0' />
                    {foldersOpen && <span className='min-w-0 flex-1 truncate'>{item.label}</span>}
                  </button>
                );
              })}
              {foldersState.error && (
                <p className={`text-dns-14N-130 text-red-800 ${foldersOpen ? 'px-2' : 'px-1 text-center'}`} title={foldersState.error}>
                  {foldersOpen ? foldersState.error : '!'}
                </p>
              )}
            </div>
          </nav>

          <section className={`${pane === 'list' ? 'flex' : 'hidden'} min-h-0 min-w-0 flex-1 flex-col`}>
            <div className='flex gap-2 border-b border-solid-gray-420 p-2'>
              <form
                className='flex min-w-0 flex-1 gap-2'
                onSubmit={(event) => {
                  event.preventDefault();
                  setAppliedQuery(query.trim());
                  setOffset(0);
                  setUid('');
                }}
              >
                <input
                  className={fieldClass}
                  value={query}
                  aria-label='メールを検索'
                  placeholder='検索'
                  onChange={(event) => setQuery(event.target.value)}
                />
              </form>
              <Button type='button' size='xs' variant='outline' aria-disabled={reloading} onClick={() => void reloadMailbox()}>
                更新
              </Button>
            </div>
            {reloading && (
              <p className='border-b border-solid-gray-420 px-3 py-1 text-dns-14N-130 text-solid-gray-700' role='status'>
                更新しています…
              </p>
            )}
            <div className='min-h-0 flex-1 overflow-y-auto'>
              {listState.isLoading && <p className='p-3 text-std-16N-170 text-solid-gray-700'>読み込んでいます…</p>}
              {listState.error && <p className='p-3 text-std-16N-170 text-red-800'>{listState.error}</p>}
              {!listState.isLoading && !listState.error && !listState.messages.length && (
                <p className='p-3 text-std-16N-170 text-solid-gray-700'>このフォルダにメールはありません</p>
              )}
              {listState.messages.map((item) => (
                <button
                  key={item.uid}
                  type='button'
                  className={`flex w-full items-baseline gap-3 border-b border-solid-gray-200 px-3 py-2 text-left ${
                    item.uid === uid ? 'bg-blue-50' : 'hover:bg-solid-gray-50'
                  }`}
                  onClick={() => openMessage(item.uid)}
                >
                  <span className='w-4 shrink-0 text-center text-dns-14N-130 text-solid-gray-700' aria-hidden={true}>
                    {item.flagged ? '★' : ''}
                  </span>
                  <span className={`w-36 shrink-0 truncate text-std-16N-170 sm:w-52 ${item.seen ? 'text-solid-gray-700' : 'font-bold text-solid-gray-900'}`}>
                    {item.from || '（差出人なし）'}
                  </span>
                  <span className={`min-w-0 flex-1 truncate text-std-16N-170 ${item.seen ? 'text-solid-gray-800' : 'font-bold text-solid-gray-900'}`}>
                    {item.subject || '（件名なし）'}
                  </span>
                  <span className='shrink-0 text-dns-14N-130 text-solid-gray-600'>{formatWhen(item.date)}</span>
                </button>
              ))}
            </div>
            <div className='flex justify-between border-t border-solid-gray-420 p-2'>
              <Button type='button' size='xs' variant='outline' aria-disabled={offset === 0} onClick={() => setOffset(Math.max(0, offset - 40))}>
                前へ
              </Button>
              <Button
                type='button'
                size='xs'
                variant='outline'
                aria-disabled={offset + listState.messages.length >= listState.total}
                onClick={() => setOffset(offset + 40)}
              >
                次へ
              </Button>
            </div>
          </section>

          <section className={`${pane === 'read' ? 'flex' : 'hidden'} min-h-0 min-w-0 flex-1 flex-col`}>
            {!uid && (
              <p className='p-4 text-std-16N-170 text-solid-gray-700'>メールを選択してください</p>
            )}
            {messageState.isLoading && <p className='p-4 text-std-16N-170 text-solid-gray-700'>読み込んでいます…</p>}
            {messageState.error && <p className='p-4 text-std-16N-170 text-red-800'>{messageState.error}</p>}
            {messageState.message && (
              <>
                <div className='flex flex-wrap items-center gap-2 border-b border-solid-gray-420 px-3 py-2'>
                  <Button type='button' size='xs' variant='text' onClick={() => setPane('list')}>
                    一覧へ
                  </Button>
                  <Button type='button' size='xs' variant='outline' aria-disabled={reloading} onClick={() => void reloadMailbox()}>
                    {reloading ? '更新しています…' : '更新'}
                  </Button>
                  <Button
                    type='button'
                    size='xs'
                    variant='outline'
                    onClick={() => {
                      const message = messageState.message;
                      if (!message) return;
                      setCompose({
                        to: addressList(message.from)[0] ?? '',
                        cc: '',
                        bcc: '',
                        subject: message.subject.startsWith('Re:') ? message.subject : `Re: ${message.subject}`,
                        body: quoted(message),
                        inReplyTo: message.messageId,
                        references: [message.references, message.messageId].filter(Boolean).join(' '),
                      });
                    }}
                  >
                    返信
                  </Button>
                  <Button
                    type='button'
                    size='xs'
                    variant='outline'
                    onClick={() => {
                      const message = messageState.message;
                      if (!message || !account) return;
                      const self = account.email;
                      const to = withoutSelf(
                        [...addressList(message.from), ...addressList(message.to)],
                        self,
                      );
                      const cc = withoutSelf(addressList(message.cc), self);
                      setCompose({
                        to: to.join(', '),
                        cc: cc.join(', '),
                        bcc: '',
                        subject: message.subject.startsWith('Re:') ? message.subject : `Re: ${message.subject}`,
                        body: quoted(message),
                        inReplyTo: message.messageId,
                        references: [message.references, message.messageId].filter(Boolean).join(' '),
                      });
                    }}
                  >
                    全員へ返信
                  </Button>
                  <Button
                    type='button'
                    size='xs'
                    variant='outline'
                    onClick={() => {
                      const message = messageState.message;
                      if (!message) return;
                      setCompose({
                        to: '',
                        cc: '',
                        bcc: '',
                        subject: message.subject.startsWith('Fwd:') ? message.subject : `Fwd: ${message.subject}`,
                        body: quoted(message),
                      });
                    }}
                  >
                    転送
                  </Button>
                  <Button
                    type='button'
                    size='xs'
                    variant='outline'
                    onClick={async () => {
                      const message = messageState.message;
                      if (!message || !account) return;
                      const ok = await actions.setFlags(account.id, folder, message.uid, {
                        flagged: !message.flagged,
                      });
                      if (ok) {
                        await messageState.mutate();
                        await listState.mutate();
                      }
                    }}
                  >
                    {messageState.message.flagged ? 'スター解除' : 'スター'}
                  </Button>
                  <Button
                    type='button'
                    size='xs'
                    variant='outline'
                    onClick={async () => {
                      const message = messageState.message;
                      if (!message || !account) return;
                      const ok = await actions.removeMessage(account.id, folder, message.uid);
                      if (ok) {
                        setUid('');
                        setPane('list');
                        await listState.mutate();
                      }
                    }}
                  >
                    削除
                  </Button>
                </div>
                <div className='border-b border-solid-gray-420 px-4 py-3'>
                  <h2 className='break-words text-std-18B-160 text-solid-gray-900'>{messageState.message.subject || '（件名なし）'}</h2>
                  <p className='mt-1 truncate text-dns-14N-130 text-solid-gray-700'>{messageState.message.from}</p>
                  <p className='text-dns-14N-130 text-solid-gray-600'>{formatWhen(messageState.message.date)}</p>
                </div>
                {!!messageState.message.attachments.length && (
                  <ul className='flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-solid-gray-420 px-3 py-2'>
                    {messageState.message.attachments.map((item) => {
                      const key = `${uid}:${item.index}`;
                      const pending = actions.downloading === key;
                      const done = actions.downloaded === key;
                      return (
                        <li key={item.index} className='flex items-center gap-2'>
                          <button
                            type='button'
                            className='text-dns-14N-130 text-blue-900 underline disabled:text-solid-gray-600 disabled:no-underline'
                            disabled={Boolean(actions.downloading)}
                            aria-busy={pending}
                            onClick={() =>
                              account &&
                              actions.downloadAttachment(account.id, folder, uid, item.index, item.filename)
                            }
                          >
                            {item.filename}
                          </button>
                          {pending && (
                            <span className='text-dns-14N-130 text-solid-gray-700' role='status'>
                              取得しています…
                            </span>
                          )}
                          {done && (
                            <span className='text-dns-14N-130 text-solid-gray-700' role='status'>
                              ダウンロードしました
                            </span>
                          )}
                        </li>
                      );
                    })}
                  </ul>
                )}
                <div className='min-h-0 flex-1 overflow-hidden'>
                  {messageState.message.html && (!messageState.message.text || !showText) ? (
                    <iframe
                      title='メール本文'
                      sandbox=''
                      className='h-full w-full border-0 bg-white'
                      srcDoc={messageState.message.html}
                    />
                  ) : (
                    <pre className='h-full overflow-auto whitespace-pre-wrap break-words p-4 text-std-16N-170 text-solid-gray-900'>
                      {renderMailText(messageState.message.text || '（本文なし）', openMailLink)}
                    </pre>
                  )}
                </div>
                {messageState.message.html && messageState.message.text && (
                  <div className='border-t border-solid-gray-420 px-3 py-1'>
                    <Button type='button' size='xs' variant='text' onClick={() => setShowText((value) => !value)}>
                      {showText ? 'HTMLで表示' : 'テキストで表示'}
                    </Button>
                  </div>
                )}
              </>
            )}
          </section>

          <div className='flex shrink-0'>
            {chatOpen && (
          <section className='absolute inset-y-0 right-10 z-20 flex w-[360px] min-w-0 max-w-[calc(100%-4.5rem)] flex-col overflow-hidden border-l border-solid-gray-420 bg-white shadow-2'>
            <div className='flex items-center justify-between border-b border-solid-gray-420 px-3 py-2'>
              <h2 className='text-std-16B-170 text-solid-gray-900'>チャット</h2>
              <Button type='button' size='xs' variant='text' onClick={() => setChatOpen(false)}>
                閉じる
              </Button>
            </div>
            <div className='flex flex-wrap gap-1 border-b border-solid-gray-420 p-2'>
              {SUGGESTIONS.map((item) => (
                <Button
                  key={item.label}
                  type='button'
                  size='xs'
                  variant='outline'
                  aria-disabled={!uid && !compose}
                  onClick={() => ask(item.text)}
                >
                  {item.label}
                </Button>
              ))}
            </div>
            <div className='min-h-0 flex-1 space-y-3 overflow-y-auto p-3'>
              {!uid && !compose && (
                <p className='text-dns-14N-130 text-solid-gray-700'>メールを開くと、その内容について頼めます。</p>
              )}
              {savedTurns.map((turn, index) => (
                <div key={`${turn.role}-${index}`} className={turn.role === 'user' ? 'text-right' : ''}>
                  <p
                    className={`inline-block max-w-full whitespace-pre-wrap rounded-8 px-3 py-2 text-left text-std-16N-170 ${
                      turn.role === 'user' ? 'bg-blue-100 text-solid-gray-900' : 'bg-solid-gray-50 text-solid-gray-900'
                    }`}
                  >
                    {turn.content}
                  </p>
                  {turn.role === 'assistant' && (uid || compose) && (
                    <div className='mt-1'>
                      <Button type='button' size='xs' variant='text' onClick={() => useReply(turn.content)}>
                        返信に使う
                      </Button>
                    </div>
                  )}
                </div>
              ))}
              {actions.busy && <p className='text-dns-14N-130 text-solid-gray-600'>考えています…</p>}
            </div>
            <form
              className='border-t border-solid-gray-420 p-2'
              onSubmit={(event) => {
                event.preventDefault();
                void ask(chatInput);
              }}
            >
              <textarea
                className='min-h-20 w-full rounded-8 border border-solid-gray-420 px-3 py-2 text-std-16N-170'
                aria-label='チャット'
                placeholder='もっと短く、英語にして、日程だけ抜き出して'
                value={chatInput}
                onChange={(event) => setChatInput(event.target.value)}
              />
              <div className='mt-2 flex justify-end'>
                <Button type='submit' size='sm' variant='solid-fill' aria-disabled={!chatInput.trim() || (!uid && !compose)}>
                  送る
                </Button>
              </div>
            </form>
          </section>
            )}
            <nav className='flex w-10 shrink-0 flex-col items-center border-l border-solid-gray-420 bg-white py-1' aria-label='チャット'>
              <button
                type='button'
                className='flex size-10 items-center justify-center rounded-8 text-solid-gray-700 hover:bg-solid-gray-50 focus-visible:outline-4 focus-visible:outline-black aria-pressed:bg-blue-50 aria-pressed:text-blue-900'
                aria-pressed={chatOpen}
                aria-label='チャット'
                title='チャット'
                onClick={() => setChatOpen((open) => !open)}
              >
                <MailChatIcon className='size-6' />
              </button>
            </nav>
          </div>
        </div>
      )}

      {browserNotice && (
        <p className='border-t border-red-200 bg-red-50 px-3 py-2 text-std-16N-170 text-red-800' role='alert'>
          {browserNotice}
        </p>
      )}

      {actions.error && (
        <p className='border-t border-red-200 bg-red-50 px-3 py-2 text-std-16N-170 text-red-800' role='alert'>
          {actions.error}
        </p>
      )}

      {accountOpen && (
        <AccountDialog
          account={editing}
          busy={actions.busy}
          onClose={() => {
            setAccountOpen(false);
            setEditing(null);
          }}
          onSave={async (input) => {
            const saved = await actions.saveAccount(input, editing?.id);
            if (!saved) return;
            await accountsState.mutate();
            setAccountId(saved.id);
            setAccountOpen(false);
            setEditing(null);
          }}
          onTest={async (input) => {
            const saved = await actions.saveAccount(input, editing?.id);
            if (!saved) return '保存できませんでした';
            await accountsState.mutate();
            setEditing(saved);
            setAccountId(saved.id);
            const result = await actions.testAccount(saved.id);
            if (!result) return actions.error || '接続を確認できませんでした';
            if (result.imap && result.smtp) return 'IMAP と SMTP の両方に接続できました。';
            return [result.imapError, result.smtpError].filter(Boolean).join(' ');
          }}
          onDelete={
            editing
              ? async () => {
                  const ok = await actions.removeAccount(editing.id);
                  if (!ok) return;
                  await accountsState.mutate();
                  setAccountOpen(false);
                  setEditing(null);
                }
              : undefined
          }
        />
      )}

      {compose && account && (
        <ComposeDialog
          draft={compose}
          plain={account.smtpSecurity === 'plain'}
          busy={actions.busy}
          error={actions.error}
          onChange={setCompose}
          onClose={() => setCompose(null)}
          attachmentMode={account.attachmentMode === 'link' ? 'link' : 'file'}
          onDraft={async (instruction, current) => {
            const answer = await actions.ask(
              account.id,
              uid ? folder : '',
              uid,
              [{ role: 'user', content: composePrompt(instruction) }],
              current,
            );
            return answer ? applyDraftText(current, answer) : null;
          }}
          onSend={async (keys) => {
            const ok = await actions.sendMail(account.id, compose, keys);
            if (ok) {
              setCompose(null);
              await listState.mutate();
            }
          }}
        />
      )}
    </div>
  );
};

const AccountDialog = ({
  account,
  busy,
  onClose,
  onSave,
  onTest,
  onDelete,
}: {
  account: MailAccount | null;
  busy: boolean;
  onClose: () => void;
  onSave: (input: AccountInput) => Promise<void>;
  onTest: (input: AccountInput) => Promise<string>;
  onDelete?: () => Promise<void>;
}) => {
  const [input, setInput] = useState<AccountInput>(
    account
      ? {
          label: account.label,
          email: account.email,
          username: account.username,
          password: '',
          imapHost: account.imapHost,
          imapPort: account.imapPort,
          imapSecurity: account.imapSecurity,
          smtpHost: account.smtpHost,
          smtpPort: account.smtpPort,
          smtpSecurity: account.smtpSecurity,
          attachmentMode: account.attachmentMode === 'link' ? 'link' : 'file',
        }
      : gmailPreset(),
  );
  const [notice, setNotice] = useState('');
  const set = (patch: Partial<AccountInput>) => setInput((current) => ({ ...current, ...patch }));

  return (
    <div className='fixed inset-0 z-30 flex items-start justify-center overflow-y-auto bg-black/40 px-4 py-8'>
      <form
        className='w-full max-w-xl rounded-8 bg-white p-4 shadow-lg'
        onSubmit={(event) => {
          event.preventDefault();
          void onSave(input);
        }}
      >
        <h2 className='text-std-18B-160 text-solid-gray-900'>{account ? 'アカウントを編集' : 'アカウントを追加'}</h2>
        <div className='mt-3 flex gap-2'>
          <Button type='button' size='xs' variant='outline' onClick={() => set(gmailPreset())}>
            Gmail
          </Button>
          <Button type='button' size='xs' variant='outline' onClick={() => set(outlookPreset())}>
            Outlook
          </Button>
        </div>
        <div className='mt-3 grid gap-3'>
          <label className='text-dns-14N-130 text-solid-gray-700'>
            表示名
            <input className={fieldClass} value={input.label} onChange={(event) => set({ label: event.target.value })} />
          </label>
          <label className='text-dns-14N-130 text-solid-gray-700'>
            メールアドレス
            <input className={fieldClass} required type='email' value={input.email} onChange={(event) => set({ email: event.target.value })} />
          </label>
          <label className='text-dns-14N-130 text-solid-gray-700'>
            ログイン名
            <input className={fieldClass} value={input.username} placeholder='空ならメールアドレス' onChange={(event) => set({ username: event.target.value })} />
          </label>
          <label className='text-dns-14N-130 text-solid-gray-700'>
            パスワード
            <input
              className={fieldClass}
              type='password'
              autoComplete='new-password'
              required={!account}
              value={input.password}
              placeholder={account ? '変更するときだけ入力' : 'アプリパスワード'}
              onChange={(event) => set({ password: event.target.value })}
            />
          </label>
          <p className='text-dns-14N-130 text-solid-gray-600'>
            Google Workspace では、通常のログインパスワードではなくアプリパスワードを使います。
          </p>
          <div className='grid gap-2 sm:grid-cols-3'>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              IMAP ホスト
              <input className={fieldClass} required value={input.imapHost} onChange={(event) => set({ imapHost: event.target.value })} />
            </label>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              ポート
              <input className={fieldClass} required type='number' value={input.imapPort} onChange={(event) => set({ imapPort: Number(event.target.value) })} />
            </label>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              暗号化
              <select className={fieldClass} value={input.imapSecurity} onChange={(event) => set({ imapSecurity: event.target.value as MailSecurity })}>
                <option value='ssl'>SSL</option>
                <option value='starttls'>STARTTLS</option>
                <option value='plain'>平文</option>
              </select>
            </label>
          </div>
          <div className='grid gap-2 sm:grid-cols-3'>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              SMTP ホスト
              <input className={fieldClass} required value={input.smtpHost} onChange={(event) => set({ smtpHost: event.target.value })} />
            </label>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              ポート
              <input className={fieldClass} required type='number' value={input.smtpPort} onChange={(event) => set({ smtpPort: Number(event.target.value) })} />
            </label>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              暗号化
              <select className={fieldClass} value={input.smtpSecurity} onChange={(event) => set({ smtpSecurity: event.target.value as MailSecurity })}>
                <option value='ssl'>SSL</option>
                <option value='starttls'>STARTTLS</option>
                <option value='plain'>平文</option>
              </select>
            </label>
          </div>
          <label className='text-dns-14N-130 text-solid-gray-700'>
            添付の送り方
            <select
              className={fieldClass}
              value={input.attachmentMode}
              onChange={(event) => set({ attachmentMode: event.target.value as AttachmentMode })}
            >
              <option value='file'>ファイルを添付して送る</option>
              <option value='link'>本文にダウンロード用のリンクを入れる</option>
            </select>
          </label>
          <p className='text-dns-14N-130 text-solid-gray-600'>
            ファイルを追加したときに、チャットと同じ個人情報の確認をします。警告が出ても、ファイルの中身は置き換えません。
          </p>
          {(input.imapSecurity === 'plain' || input.smtpSecurity === 'plain') && (
            <p className='text-dns-14N-130 text-red-800'>平文では通信が暗号化されません。</p>
          )}
          {notice && <p className='text-std-16N-170 text-solid-gray-800'>{notice}</p>}
        </div>
        <div className='mt-4 flex flex-wrap justify-end gap-2'>
          {onDelete && (
            <Button type='button' size='sm' variant='outline' aria-disabled={busy} onClick={() => void onDelete()}>
              削除
            </Button>
          )}
          <Button
            type='button'
            size='sm'
            variant='outline'
            aria-disabled={busy}
            onClick={async () => setNotice(await onTest(input))}
          >
            接続を確認
          </Button>
          <Button type='button' size='sm' variant='text' onClick={onClose}>
            閉じる
          </Button>
          <Button type='submit' size='sm' variant='solid-fill' aria-disabled={busy}>
            保存
          </Button>
        </div>
      </form>
    </div>
  );
};

const COMPOSE_HINTS = [
  { label: '丁寧に短く', text: '丁寧に、短く書いてください。署名は入れないでください。' },
  { label: 'お礼', text: '受け取った内容へのお礼を、丁寧に短く書いてください。署名は入れないでください。' },
  { label: '日程を提案', text: '候補日を3つ挙げて、都合を尋ねてください。丁寧に、短く。署名は入れないでください。' },
  { label: '英語で', text: '英語で書いてください。丁寧に、短く。署名は入れないでください。' },
  { label: '丁寧に断る', text: '依頼を丁寧に断ってください。理由は一言だけ。署名は入れないでください。' },
  { label: 'もっと短く', text: '今の下書きを、内容は残して半分くらいの長さにしてください。' },
];

const composePrompt = (instruction: string): string =>
  [
    '依頼に沿って、送るメールの件名と本文を書いてください。',
    '前置き、解説、署名は書かないでください。',
    '次の形式だけを返してください。',
    '件名: 1行の件名',
    '本文:',
    '本文をここに書く',
    '',
    `依頼: ${instruction.trim()}`,
  ].join('\n');

const applyDraftText = (draft: MailDraft, text: string): MailDraft => {
  const normalized = text.replace(/\r\n/g, '\n').trim();
  const matched = normalized.match(/^件名[:：]\s*(.+)\n+本文[:：]\s*\n?([\s\S]*)$/);
  if (!matched) return { ...draft, body: normalized || draft.body };
  const subject = matched[1].trim();
  const body = matched[2].trim();
  return {
    ...draft,
    subject: subject && subject !== '1行の件名' ? subject : draft.subject,
    body: body || draft.body,
  };
};

const MAX_COMPOSE_FILES = 5;
const MAX_COMPOSE_FILE_BYTES = 15 * 1024 * 1024;

type ComposeFile = {
  id: string;
  name: string;
  key: string;
  uploading: boolean;
  error: string;
  warned: boolean;
  message: string;
  hits: PiiHit[];
};

const ComposeDialog = ({
  draft,
  plain,
  busy,
  error,
  attachmentMode,
  onChange,
  onClose,
  onDraft,
  onSend,
}: {
  draft: MailDraft;
  plain: boolean;
  busy: boolean;
  error: string;
  attachmentMode: AttachmentMode;
  onChange: (draft: MailDraft) => void;
  onClose: () => void;
  onDraft: (instruction: string, draft: MailDraft) => Promise<MailDraft | null>;
  onSend: (keys: string[]) => void;
}) => {
  const [hint, setHint] = useState('');
  const [writing, setWriting] = useState(false);
  const [files, setFiles] = useState<ComposeFile[]>([]);
  const [fileNote, setFileNote] = useState('');
  const fileInputRef = useRef<HTMLInputElement>(null);
  const droppedFiles = useRef(new Set<string>());
  const uploading = files.some((item) => item.uploading);
  const fileError = files.some((item) => item.error);

  const patchFile = (id: string, patch: Partial<ComposeFile>) => {
    setFiles((current) => current.map((item) => (item.id === id ? { ...item, ...patch } : item)));
  };

  const addFiles = async (list: FileList | null) => {
    const selected = Array.from(list ?? []);
    if (fileInputRef.current) fileInputRef.current.value = '';
    if (selected.length === 0) return;
    const room = MAX_COMPOSE_FILES - files.length;
    if (room <= 0) {
      setFileNote('添付ファイルは5件までです。');
      return;
    }
    setFileNote(selected.length > room ? '添付ファイルは5件までです。' : '');
    for (const file of selected.slice(0, room)) {
      const id = crypto.randomUUID();
      if (file.size <= 0 || file.size > MAX_COMPOSE_FILE_BYTES) {
        setFiles((current) => [
          ...current,
          {
            id,
            name: file.name || 'attachment',
            key: '',
            uploading: false,
            error: '15MB までのファイルを追加できます。',
            warned: false,
            message: '',
            hits: [],
          },
        ]);
        continue;
      }
      setFiles((current) => [
        ...current,
        {
          id,
          name: file.name || 'attachment',
          key: '',
          uploading: true,
          error: '',
          warned: false,
          message: '',
          hits: [],
        },
      ]);
      try {
        const mediaFormat = file.name.includes('.') ? file.name.split('.').pop() || 'bin' : 'bin';
        const signed = await fileApi.getSignedUrl({ filename: file.name || 'attachment', mediaFormat });
        const scan = await fileApi.uploadFile(signed.data, { file });
        const key = fileObjectKeyFromUrl(signed.data) ?? '';
        if (!key) throw new Error('key');
        if (droppedFiles.current.has(id)) {
          void fileApi.deleteUploadedFile(key).catch(() => undefined);
          return;
        }
        patchFile(id, {
          key,
          uploading: false,
          warned: Boolean(scan?.warned),
          message: scan?.message || '',
          hits: scan?.hits ?? [],
        });
        if (scan?.pii_pending && scan.pii_poll_url) {
          const ner = await fileApi.pollUploadPii(scan.pii_poll_url);
          if (ner?.ready) {
            patchFile(id, {
              warned: Boolean(ner.warned),
              message: ner.message || '',
              hits: ner.hits ?? [],
            });
          }
        }
      } catch {
        patchFile(id, { uploading: false, error: 'アップロードに失敗しました。外して、もう一度追加してください。' });
      }
    }
  };

  const removeFile = (file: ComposeFile) => {
    droppedFiles.current.add(file.id);
    setFiles((current) => current.filter((item) => item.id !== file.id));
    if (file.key) void fileApi.deleteUploadedFile(file.key).catch(() => undefined);
  };

  const write = async (instruction: string) => {
    const text = instruction.trim();
    if (!text || writing) return;
    setHint(text);
    setWriting(true);
    const next = await onDraft(text, draft);
    if (next) onChange(next);
    setWriting(false);
  };

  return (
    <div className='fixed inset-0 z-30 flex items-start justify-center overflow-y-auto bg-black/40 px-4 py-8'>
      <form
        className='flex max-h-[calc(100dvh-4rem)] w-full max-w-5xl flex-col rounded-8 bg-white p-4 shadow-lg'
        onSubmit={(event) => {
          event.preventDefault();
          if (writing || uploading || fileError) return;
          onSend(files.filter((item) => item.key).map((item) => item.key));
        }}
      >
        <h2 className='text-std-18B-160 text-solid-gray-900'>メールを作成</h2>
        <div className='mt-3 grid min-h-0 flex-1 gap-4 overflow-y-auto lg:grid-cols-2'>
          <section className='rounded-8 border border-solid-gray-420 bg-solid-gray-50 p-3'>
            <p className='text-std-16B-170 text-solid-gray-900'>何を書きますか</p>
            <p className='mt-1 text-dns-14N-130 text-solid-gray-700'>
              用件を書くと、件名と本文の下書きを作ります。送る前に直せます。
            </p>
            <textarea
              className='mt-3 min-h-28 w-full rounded-8 border border-solid-gray-420 bg-white px-3 py-2 text-std-16N-170'
              aria-label='書きたい内容'
              placeholder='来週の打ち合わせを、火曜か水曜の午後で打診する。丁寧に、短く。'
              value={hint}
              onChange={(event) => setHint(event.target.value)}
            />
            <div className='mt-2 flex flex-wrap gap-1'>
              {COMPOSE_HINTS.map((item) => (
                <Button key={item.label} type='button' size='xs' variant='outline' aria-disabled={writing} onClick={() => void write(item.text)}>
                  {item.label}
                </Button>
              ))}
            </div>
            <div className='mt-3 flex items-center gap-3'>
              <Button type='button' size='sm' variant='solid-fill' aria-disabled={!hint.trim() || writing} onClick={() => void write(hint)}>
                下書きを書く
              </Button>
              {writing && (
                <p className='text-dns-14N-130 text-solid-gray-700' role='status'>
                  書いています…
                </p>
              )}
            </div>
            {error && (
              <p className='mt-2 text-dns-14N-130 text-red-800' role='alert'>
                {error}
              </p>
            )}
          </section>
          <section className='grid content-start gap-3'>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              宛先
              <input className={fieldClass} value={draft.to} onChange={(event) => onChange({ ...draft, to: event.target.value })} />
            </label>
            <details className='text-dns-14N-130 text-solid-gray-700'>
              <summary className='cursor-pointer'>Cc と Bcc</summary>
              <label className='mt-2 block'>
                Cc
                <input className={fieldClass} value={draft.cc} onChange={(event) => onChange({ ...draft, cc: event.target.value })} />
              </label>
              <label className='mt-2 block'>
                Bcc
                <input className={fieldClass} value={draft.bcc} onChange={(event) => onChange({ ...draft, bcc: event.target.value })} />
              </label>
            </details>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              件名
              <input className={fieldClass} value={draft.subject} onChange={(event) => onChange({ ...draft, subject: event.target.value })} />
            </label>
            <label className='text-dns-14N-130 text-solid-gray-700'>
              本文
              <textarea
                className='min-h-64 w-full rounded-8 border border-solid-gray-420 px-3 py-2 text-std-16N-170'
                value={draft.body}
                onChange={(event) => onChange({ ...draft, body: event.target.value })}
              />
            </label>
            <div>
              <div className='flex flex-wrap items-center gap-2'>
                <Button type='button' size='xs' variant='outline' onClick={() => fileInputRef.current?.click()}>
                  ファイルを追加
                </Button>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  {attachmentMode === 'link'
                    ? '本文の末尾に、ダウンロード用のリンクを入れます。'
                    : 'ファイルをメールに添付して送ります。'}
                </p>
              </div>
              <input
                ref={fileInputRef}
                className='hidden'
                type='file'
                multiple
                onChange={(event) => void addFiles(event.target.files)}
              />
              {fileNote && <p className='mt-2 text-dns-14N-130 text-red-800'>{fileNote}</p>}
              <ul className='mt-2 grid gap-2'>
                {files.map((file) => (
                  <li key={file.id} className='rounded-8 border border-solid-gray-420 px-3 py-2'>
                    <div className='flex items-start justify-between gap-2'>
                      <p className='text-dns-14N-130 text-solid-gray-800'>
                        {file.name}
                        {file.uploading && <span className='ml-2 text-solid-gray-600'>確認しています…</span>}
                      </p>
                      <Button type='button' size='xs' variant='text' onClick={() => removeFile(file)}>
                        外す
                      </Button>
                    </div>
                    {file.error && <p className='text-dns-14N-130 text-red-800'>＊{file.error}</p>}
                    {file.warned && !file.error && (
                      <div className='whitespace-pre-wrap text-orange-800'>
                        <p className='text-dns-14N-130'>
                          ＊{file.message.split('\n')[0] || '個人情報の可能性があります。'}
                        </p>
                        {file.hits.slice(0, 6).map((hit, index) => (
                          <p key={`${hit.category}-${hit.offset ?? index}`} className='text-dns-14N-130'>
                            {hit.category}: 「{hit.context || hit.match}」
                          </p>
                        ))}
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            </div>
            {plain && <p className='text-dns-14N-130 text-red-800'>平文では通信が暗号化されません。</p>}
          </section>
        </div>
        <div className='mt-4 flex justify-end gap-2'>
          <Button type='button' size='sm' variant='text' onClick={onClose}>
            閉じる
          </Button>
          <Button type='submit' size='sm' variant='solid-fill' aria-disabled={busy || writing || uploading || fileError}>
            送信
          </Button>
        </div>
      </form>
    </div>
  );
};
