import type React from 'react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { PiBookOpenBold } from 'react-icons/pi';
import { useLocation, useNavigate } from 'react-router';
import { PageTitle } from '@/components/PageTitle';
import { BreadcrumbsNav } from '@/components/ui/BreadcrumbsNav';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { ProgressIndicator } from '@/components/ui/dads/ProgressIndicator';
import { APP_TITLE } from '@/constants';
import { ChatHints } from '@/features/chat/components/ChatHints';
import { ChatHistorySidebar } from '@/features/chat/components/ChatHistorySidebar';
import { ChatInput } from '@/features/chat/components/ChatInput';
import { ChatMessage } from '@/features/chat/components/ChatMessage';
import { ChatNotificationDialog } from '@/features/chat/components/ChatNotificationDialog';
import { ChatStickyHeader } from '@/features/chat/components/ChatStickyHeader';
import { DialogPromptList } from '@/features/chat/components/DialogPromptList';
import { DialogSaveSystemContext } from '@/features/chat/components/DialogSaveSystemContext';
import { FileDrop } from '@/features/chat/components/FileDrop';
import { Title } from '@/features/chat/components/Title';
import { useChatAnnouncementDelay } from '@/features/chat/hooks/useChatAnnouncementDelay';
import { useChatSubmit } from '@/features/chat/hooks/useChatSubmit';
import { useChatTitle } from '@/features/chat/hooks/useChatTitle';
import { useFileUploadable } from '@/features/chat/hooks/useFileUploadable';
import { useReset } from '@/features/chat/hooks/useReset';
import { useSetDefaultValues } from '@/features/chat/hooks/useSetDefaultValues';
import { useChatStore } from '@/features/chat/stores/useChatStore';
import { ExAppUsageMarkdownRenderer } from '@/features/exapp/components/ExAppUsageMarkdownRenderer';
import { useChat } from '@/hooks/useChat';
import { useChatApi } from '@/hooks/useChatApi';
import { useFollow } from '@/hooks/useFollow';
import { useLiveStatusMessage } from '@/hooks/useLiveStatusMessage';
import { useScreen } from '@/hooks/useScreen';
import { useUsecasePath } from '@/hooks/useUsecasePath';
import { openExternalLink } from '@/open-genai/browser/browserWindow';
import { useSystemContext } from './hooks/useSystemContext';
import { ChatPageQueryParams } from './types';

const CHAT_LAST_KEY = 'chat-last-id';

const rememberedChatId = () => {
  try {
    return sessionStorage.getItem(CHAT_LAST_KEY) || '';
  } catch {
    return '';
  }
};

const rememberChatId = (id: string) => {
  try {
    if (id) sessionStorage.setItem(CHAT_LAST_KEY, id);
    else sessionStorage.removeItem(CHAT_LAST_KEY);
  } catch {
    /* 保存できなくても画面は動く */
  }
};

const hasText = (value: unknown) => typeof value === 'string' && value.trim() !== '';

/** 他画面からの転送（本文かシステムプロンプト）がある。直前の会話へは戻さない。 */
const hasChatTransfer = (
  locationState: { content?: unknown; systemContext?: unknown } | null | undefined,
  search: string,
) => {
  if (hasText(locationState?.content) || hasText(locationState?.systemContext)) {
    return true;
  }
  const params = new URLSearchParams(search);
  return hasText(params.get('content')) || hasText(params.get('systemContext'));
};

export const ChatPage = () => {
  const {
    setContent,
    saveSystemContext,
    setInputSystemContext,
    setSystemContextTitle,
    setIsDragOver,
    shouldAutoSubmit,
    setHasSent,
    webSearching,
  } = useChatStore();

  const { search, state } = useLocation();
  const { usecase, chatId } = useUsecasePath();
  const navigate = useNavigate();
  const { error: missingChat } = useChatApi().findChatById(chatId);

  useEffect(() => {
    if (chatId) {
      rememberChatId(chatId);
      return;
    }
    if (state?.shouldReset) {
      rememberChatId('');
      return;
    }
    // 文字起こしやプロンプトなどからの転送は、新しい会話の入力欄へ載せる。
    if (hasChatTransfer(state, search)) {
      return;
    }
    const lastId = rememberedChatId();
    if (lastId) navigate(`/chat/${lastId}`, { replace: true });
  }, [chatId, navigate, search, state]);

  useEffect(() => {
    if (!chatId || !missingChat) return;
    rememberChatId('');
    navigate('/chat', { replace: true, state: { shouldReset: true } });
  }, [chatId, missingChat, navigate]);
  const { scrollTopAnchorRef, scrollBottomAnchorRef } = useScreen({
    useWindowScroll: true,
  });

  const [showSystemContextDialog, setShowSystemContextDialog] = useState(false);
  const [showPromptListDialog, setShowPromptListDialog] = useState(false);
  const [isNotificationDialogOpen, setIsNotificationDialogOpen] = useState(false);
  const [helpOpen, setHelpOpen] = useState(false);
  const [browserNotice, setBrowserNotice] = useState('');
  const browserWindowRef = useRef<Window | null>(null);
  const openChatLink = useCallback((url: string) => {
    void openExternalLink(browserWindowRef.current, url).then((result) => {
      browserWindowRef.current = result.window;
      setBrowserNotice(result.notice);
    });
  }, []);
  const { systemContextList, onSaveSystemContext, onDeleteSystemContext, onUpdateSystemContext } =
    useSystemContext();

  const {
    loading,
    loadingMessages,
    isEmpty,
    messages,
    clear,
    postChat,
    updateSystemContext,
    getCurrentSystemContext,
    retryGeneration,
    chatTitle,
    sessionChatId,
  } = useChat(usecase, chatId);

  const { scrollableContainer, setFollowing } = useFollow();

  useReset();

  // 履歴を持つチャットのメッセージ読み込み完了時に最下部へスクロール
  useEffect(() => {
    if (chatId && !loadingMessages && !isEmpty) {
      setFollowing(true);
    }
  }, [chatId, loadingMessages, isEmpty, setFollowing]);

  // 画面遷移時に出力が残る問題の対応
  // メッセージが空の時はテキストをクリア（自動送信時・クエリパラメータ指定時・
  // プロンプトテンプレートからの本文引き継ぎ時は除く）
  useEffect(() => {
    if (messages.length === 0 && !shouldAutoSubmit && search === '' && !state?.content) {
      setContent('');
    }
  }, [messages, setContent, shouldAutoSubmit, search, state]);

  const { title, appName = 'チャット', description, howToUse } = useChatTitle(chatTitle);

  const { accept, fileUploadable } = useFileUploadable();

  useSetDefaultValues(systemContextList);

  const currentSystemContext = getCurrentSystemContext();

  const { onSend, onRetry } = useChatSubmit({
    usecase,
    postChat,
    retryGeneration,
    updateSystemContext,
    getCurrentSystemContext,
    loading,
    setFollowing,
    messages,
  });

  const onReset = useCallback(() => {
    clear();
    setContent('');
    setSystemContextTitle('');
    setHasSent(false);
  }, [clear, setSystemContextTitle, setHasSent, setContent]);

  const onNewChat = useCallback(() => {
    onReset();
    navigate('/chat', { state: { shouldReset: true } });
    document.getElementById('window-title')?.focus();
  }, [navigate, onReset]);

  useEffect(() => {
    // URLにクエリパラメータがある場合は useSetDefaultValues に任せる
    if (search !== '') {
      return;
    }
    // state に systemContext が含まれる場合は useSetDefaultValues に任せる（トップチャットからの遷移等）
    if (state?.systemContext) {
      return;
    }
    setInputSystemContext(currentSystemContext);
  }, [currentSystemContext, setInputSystemContext, search, state]);

  const onClickSamplePrompt = (params: ChatPageQueryParams) => {
    setContent(params.content ?? '');
    updateSystemContext(params.systemContext ?? '');
  };

  const handleDragOver = (event: React.DragEvent) => {
    // ファイルドラッグ時にオーバーレイを表示
    event.preventDefault();
    setIsDragOver(true);
  };

  const lastMessage = messages.length > 0 ? messages[messages.length - 1] : null;

  const { announcementDelay } = useChatAnnouncementDelay({
    isFromTopChat: !!state?.autoSubmit,
    loading,
    isEmpty,
  });

  const { liveStatusMessage } = useLiveStatusMessage({
    active: lastMessage?.role === 'assistant' || loading,
    loading: loading,
    startDelay: announcementDelay,
    messages: {
      loading: 'AIが回答を生成しています...',
      loadingContinue: 'AIが引き続き回答を生成しています...',
      completed: lastMessage?.content
        ? `AIの回答：${lastMessage.content}`
        : 'AIの回答がありません。',
    },
  });

  return (
    <>
      <PageTitle title={`${title}${APP_TITLE ? ` | ${APP_TITLE}` : ''}`} />
      <div
        onDragOver={fileUploadable ? handleDragOver : undefined}
        className='relative mx-auto grid grid-cols-1 grid-rows-[auto_1fr] max-w-(--page-width) min-h-[calc(100vh-var(--header-height))] px-4 py-2 lg:px-6'
      >
        <div>
          <BreadcrumbsNav
            items={
              chatId
                ? [{ label: 'ホーム', to: '/' }, { label: appName, to: '/chat' }, { label: title }]
                : [{ label: 'ホーム', to: '/' }, { label: appName }]
            }
          />
          <div className='mt-1 flex min-w-0 items-center gap-3'>
            <div className='flex min-w-0 flex-1 items-center gap-3'>
              <Title title={title} />
              {!chatId && description && (
                <p
                  className='min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600'
                  title={description}
                >
                  {description}
                </p>
              )}
            </div>
            <div className='flex shrink-0 items-center gap-2'>
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='inline-flex items-center gap-1'
                onClick={() => setHelpOpen(true)}
              >
                <PiBookOpenBold aria-hidden={true} className='size-4' />
                使い方
              </Button>
              {!isEmpty && !loadingMessages && (
                <Button
                  variant='solid-fill'
                  size='sm'
                  className='text-nowrap lg:hidden'
                  onClick={onNewChat}
                >
                  新規チャット
                </Button>
              )}
            </div>
          </div>
        </div>

        <div className='mt-3 flex justify-between gap-10 xl:gap-16'>
          <div className='flex min-w-0 flex-1 max-w-[calc(1056/16*1rem)] flex-col'>
            <ChatStickyHeader
              title={title}
              currentSystemContext={currentSystemContext}
              onOpenNotificationDialog={() => setIsNotificationDialogOpen(true)}
              onOpenSystemContextDialog={() => setShowSystemContextDialog(true)}
              onOpenPromptListDialog={() => setShowPromptListDialog(true)}
            />

            <div className='flex-1 py-4 px-2 lg:pb-6'>
              <div ref={scrollTopAnchorRef} />

              {loadingMessages && (
                <div className='relative grid min-h-[50vh] w-full place-content-center'>
                  <ProgressIndicator isLarge={true} label='読み込み中...' />
                </div>
              )}

              <div ref={scrollableContainer} className='flex flex-col gap-4'>
                {!isEmpty &&
                  messages.map((chat, idx) => (
                    <ChatMessage
                      key={chat.messageId ?? `message-${idx}`}
                      chatContent={chat}
                      chatId={chatId || sessionChatId}
                      loading={loading && idx === messages.length - 1}
                      allowRetry={idx === messages.length - 1}
                      retryGeneration={onRetry}
                      onOpenLink={openChatLink}
                    />
                  ))}
                {webSearching && (
                  <article
                    className='border border-solid-gray-420 bg-white p-4 rounded-12 lg:px-6'
                    role='status'
                  >
                    <div className='flex items-center gap-2 text-solid-gray-700'>
                      <ProgressIndicator />
                      Webを検索しています…
                    </div>
                  </article>
                )}
              </div>

              <div ref={scrollBottomAnchorRef} />
            </div>

            {browserNotice && (
              <p className='px-2 text-dns-14N-130 text-red-800' role='alert'>
                {browserNotice}
              </p>
            )}

            <div className='sticky bottom-0 z-1'>
              <ChatInput onSend={onSend} fileUpload={fileUploadable} accept={accept} />
            </div>
          </div>

          <div className='hidden shrink-0 lg:block lg:w-56 xl:w-64'>
            <div className='sticky top-[calc(var(--header-height))] pb-2'>
              <div className='grid grid-cols-1 grid-rows-[auto_1fr] max-h-[calc(100vh-var(--header-height)-1.5rem)] gap-6'>
                <Button variant='solid-fill' size='lg' className='w-full' onClick={onNewChat}>
                  新規チャット
                </Button>
                <ChatHistorySidebar scope='chat' />
              </div>
            </div>
          </div>
        </div>
      </div>

      <FileDrop fileUpload={fileUploadable} accept={accept} />

      <div aria-live='assertive' aria-atomic='true' className='sr-only'>
        {liveStatusMessage}
      </div>

      <DialogSaveSystemContext
        isOpen={showSystemContextDialog}
        systemContext={saveSystemContext}
        onClose={() => setShowSystemContextDialog(false)}
        onSave={async (title, systemContext, options) => {
          try {
            await onSaveSystemContext(title, systemContext, options);
            setSystemContextTitle(title);
          } catch (e) {
            console.error(e);
          }
        }}
      />

      <DialogPromptList
        isOpen={showPromptListDialog}
        onClick={onClickSamplePrompt}
        systemContextList={systemContextList}
        onClickDeleteSystemContext={onDeleteSystemContext}
        onClickUpdateSystemContext={onUpdateSystemContext}
        onClose={() => setShowPromptListDialog(false)}
      />

      <ChatNotificationDialog
        isOpen={isNotificationDialogOpen}
        onClose={() => setIsNotificationDialogOpen(false)}
      />

      <CustomDialog isOpen={helpOpen} onClose={() => setHelpOpen(false)}>
        <CustomDialogPanel className='max-w-2xl'>
          <CustomDialogHeader hasClose onClose={() => setHelpOpen(false)}>
            使い方
          </CustomDialogHeader>
          <CustomDialogBody>
            {howToUse ? <ExAppUsageMarkdownRenderer content={howToUse} size='sm' /> : <ChatHints />}
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </>
  );
};
