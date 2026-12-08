import {
  Chat,
  ExtraData,
  ListChatsResponse,
  Model,
  RecordedMessage,
  Role,
  ShownMessage,
  StreamingChunk,
  ToBeRecordedMessage,
  UnrecordedMessage,
  UploadedFileType,
} from 'genai-web';
import { produce } from 'immer';
import { useEffect, useMemo, useRef } from 'react';
import { SWRInfiniteKeyedMutator } from 'swr/infinite';
import { createWithEqualityFn as create } from 'zustand/traditional';
import { createChat, createMessages, predictStream, predictTitle } from '@/lib/chatApi';
import { isApiError } from '@/lib/fetcher';
import { decomposeId } from '@/utils/decomposeId';
import { newId } from '@/utils/uuid';
import { getS3Uri } from '@/lib/fileApi';
import {
  availableTextModelIds,
  findModelByModelId,
  modelIdFromMessages,
  MODELS,
  resolveSelectedModel,
  resolveSelectedModelId,
} from '@/models';
import { useSelectedModel } from './useSelectedModel';
import { getPrompter } from '../prompts';
import { useChatApi } from './useChatApi';
import { useChatList } from './useChatList';

type GenerationMode = 'normal' | 'continue' | 'retry';

const streamAborts = new Map<string, AbortController>();

const isAbortError = (error: unknown): boolean => {
  return error instanceof Error && error.name === 'AbortError';
};

const stopChatStream = (id: string) => {
  streamAborts.get(id)?.abort();
};

export type GenerateOptions = {
  ignoreHistory?: boolean;
  preProcessInput?: (messages: ShownMessage[]) => ShownMessage[];
  postProcessOutput?: (message: string) => string;
  sessionId?: string;
  uploadedFiles?: UploadedFileType[];
  extraData?: ExtraData[];
  overrideModelType?: Model['type'];
  setSessionId?: (sessionId: string) => void;
  base64Cache?: Record<string, string>;
  /** 画面の発言には残さず、今回のモデル入力にだけ足すナレッジ抜粋。 */
  knowledgeContext?: string;
  /** 画面の発言には残さず、今回のモデル入力にだけ足す Web 検索抜粋。 */
  webSearchContext?: string;
};

const useChatStore = create<{
  chats: {
    [id: string]: {
      chat?: Chat;
      messages: ShownMessage[];
      stopReason: string;
    };
  };
  modelIds: {
    [id: string]: string;
  };
  loading: {
    [id: string]: boolean;
  };
  base64Cache: { [key: string]: string };
  getModelId: (id: string) => string;
  setModelId: (id: string, newModelId: string) => void;
  setLoading: (id: string, newLoading: boolean) => void;
  init: (id: string) => void;
  clear: (id: string) => void;
  restore: (id: string, messages: RecordedMessage[], chat: Chat) => void;
  updateSystemContext: (id: string, systemContext: string) => void;
  getCurrentSystemContext: (id: string) => string;
  pushMessage: (id: string, role: Role, content: string) => void;
  popMessage: (id: string) => ShownMessage | undefined;
  post: (
    id: string,
    content: string,
    mutateListChat: SWRInfiniteKeyedMutator<ListChatsResponse[]>,
    options?: GenerateOptions,
  ) => Promise<void>;
  continueGeneration: (
    id: string,
    mutateListChat: SWRInfiniteKeyedMutator<ListChatsResponse[]>,
    options?: GenerateOptions,
  ) => Promise<void>;
  retryGeneration: (
    id: string,
    mutateListChat: SWRInfiniteKeyedMutator<ListChatsResponse[]>,
    options?: GenerateOptions,
  ) => Promise<void>;
  getStopReason: (id: string) => string;
}>((set, get) => {
  const getModelId = (id: string) => {
    return get().modelIds[id] || '';
  };

  const setModelId = (id: string, newModelId: string) => {
    if (!newModelId) {
      return;
    }
    set((state) => {
      return {
        modelIds: {
          ...state.modelIds,
          [id]: newModelId,
        },
        // モデル変更時は systemContext を新モデル用 prompter に追随させる
        // ただし登録済みチャット（chat.chat あり）は保存時の systemContext を尊重して更新しない
        chats: produce(state.chats, (draft) => {
          const chat = draft[id];
          if (!chat || chat.chat) {
            return;
          }
          const prompter = getPrompter(newModelId);
          const systemContext = prompter.systemContext(id);
          const idx = chat.messages.findIndex((m) => m.role === 'system');
          if (idx > -1) {
            chat.messages[idx].content = systemContext;
          }
        }),
      };
    });
  };

  const setLoading = (id: string, newLoading: boolean) => {
    set((state) => {
      return {
        loading: {
          ...state.loading,
          [id]: newLoading,
        },
      };
    });
  };

  const initChat = (id: string, messages: UnrecordedMessage[], chat?: Chat) => {
    set((state) => {
      return {
        chats: produce(state.chats, (draft) => {
          draft[id] = {
            chat,
            messages,
            stopReason: '',
          };
        }),
        base64Cache: {},
      };
    });
  };

  const initChatWithSystemContext = (id: string) => {
    const prompter = getPrompter(getModelId(id));
    const systemContext = prompter.systemContext(id);

    initChat(id, [{ role: 'system', content: systemContext }], undefined);
  };

  const setTitle = (id: string, title: string) => {
    set((state) => {
      return {
        chats: produce(state.chats, (draft) => {
          if (draft[id].chat) {
            draft[id].chat!.title = title;
          }
        }),
      };
    });
  };

  const setPredictedTitle = async (id: string) => {
    const modelId = getModelId(id);
    const model = findModelByModelId(modelId)!;
    const prompter = getPrompter(modelId);
    const title = await predictTitle({
      model,
      chat: get().chats[id].chat!,
      prompt: prompter.setTitlePrompt({
        messages: omitUnusedMessageProperties(get().chats[id].messages),
      }),
      id: '/title',
    });
    setTitle(id, title);
  };

  const createChatIfNotExist = async (id: string, chat?: Chat): Promise<string> => {
    if (chat) {
      return chat.chatId;
    }

    const { chat: newChat } = await createChat({ usecase: id });

    set((state) => {
      const newChats = produce(state.chats, (draft) => {
        draft[id].chat = newChat;
      });

      return {
        chats: newChats,
      };
    });

    return newChat.chatId;
  };

  const addMessageIdsToUnrecordedMessages = (id: string): ToBeRecordedMessage[] => {
    const toBeRecordedMessages: ToBeRecordedMessage[] = [];

    set((state) => {
      const newChats = produce(state.chats, (draft) => {
        for (const m of draft[id].messages) {
          if (!m.createdDate) {
            if (!m.messageId) {
              m.messageId = newId();
            }
            const match = id.match(/([^/]+)/);
            if (match) {
              m.usecase = '/' + match[1];
            } else {
              m.usecase = id;
            }
            // 参照が切れるとエラーになるため clone する
            toBeRecordedMessages.push(JSON.parse(JSON.stringify(m)) as ToBeRecordedMessage);
          }
        }
      });

      return {
        chats: newChats,
      };
    });

    return toBeRecordedMessages;
  };

  const replaceMessages = (id: string, messages: RecordedMessage[]) => {
    set((state) => {
      const newChats = produce(state.chats, (draft) => {
        for (const m of messages) {
          const idx = draft[id].messages
            .map((_m: ShownMessage) => _m.messageId)
            .indexOf(m.messageId);

          if (idx >= 0) {
            draft[id].messages[idx] = m;
          }
        }
      });

      return {
        chats: newChats,
      };
    });
  };

  const formatMessageProperties = (
    messages: ShownMessage[],
    uploadedFiles?: UploadedFileType[],
    extraData?: ExtraData[],
    base64Cache?: Record<string, string>,
  ): UnrecordedMessage[] => {
    return messages.map((m) => {
      // LLM で推論する形式に extraData を変換する
      const convertedFiles: ExtraData[] | undefined = m.extraData
        ?.flatMap((data): ExtraData => {
          if (data.type === 'video') {
            // Send S3 location for video
            // https:// 形式の S3 URL から s3:// 形式の S3 URI に変換する
            const s3Uri = getS3Uri(data.source.data ?? '');
            return {
              type: data.type,
              name: data.name,
              source: {
                type: 's3',
                mediaType: data.source.mediaType,
                data: s3Uri,
              },
            };
          } else {
            // Otherwise (image and file) send base64 encoded data
            // 推論する際は"data:image/png..." のといった情報は必要ないため、削除する
            const base64EncodedData =
              uploadedFiles
                ?.find((uploadedFile) => uploadedFile.s3Url === data.source.data)
                ?.base64EncodedData?.replace(/^data:(.*,)?/, '') ??
              base64Cache?.[data.source.data]?.replace(/^data:(.*,)?/, '');

            // Base64 エンコードされた画像情報を設定する
            return {
              type: data.type,
              name: data.name,
              source: {
                type: 'base64',
                mediaType: data.source.mediaType,
                data: base64EncodedData ?? '',
              },
            };
          }
        })
        .filter((data) => {
          if (!data.source.data) {
            return false;
          }
          return true;
        });
      return {
        role: m.role,
        content: m.content,
        extraData: [...(convertedFiles ?? []), ...(extraData ?? [])],
      };
    });
  };

  const omitUnusedMessageProperties = (messages: ShownMessage[]): UnrecordedMessage[] => {
    return messages.map((m) => {
      return {
        role: m.role,
        content: m.content,
      };
    });
  };

  const addChunkToAssistantMessage = (id: string, chunk: string, trace?: string, model?: Model) => {
    set((state) => {
      const newChats = produce(state.chats, (draft) => {
        const oldAssistantMessage = draft[id].messages.pop()!;
        const newAssistantMessage: UnrecordedMessage = {
          ...oldAssistantMessage,
          role: 'assistant',
          // 新規モデル追加時は、デフォルトで Claude の prompter が利用されるため
          // 出力が <output></output> で囲まれる可能性がある
          // 以下の処理ではそれに対応するため、<output></output> xml タグを削除している
          content: (oldAssistantMessage.content + chunk).replace(/(<output>|<\/output>)/g, ''),
          trace: (oldAssistantMessage.trace || '') + (trace || ''),
          llmType: model?.modelId,
        };
        draft[id].messages.push(newAssistantMessage);
      });
      return {
        chats: newChats,
      };
    });
  };

  const updateStopReason = (id: string, stopReason: string) => {
    set((state) => {
      return {
        chats: produce(state.chats, (draft) => {
          draft[id].stopReason = stopReason;
        }),
      };
    });
  };

  const getStopReason = (id: string) => {
    const chat = get().chats[id];
    if (chat) {
      return chat.stopReason;
    }
    return '';
  };

  const generateMessage = async (
    generationMode: GenerationMode,
    id: string,
    mutateListChat: SWRInfiniteKeyedMutator<ListChatsResponse[]>,
    options: GenerateOptions = {},
  ) => {
    const {
      ignoreHistory = false,
      preProcessInput,
      postProcessOutput,
      sessionId,
      uploadedFiles,
      extraData,
      overrideModelType,
      setSessionId = () => {},
      base64Cache,
      knowledgeContext,
      webSearchContext,
    } = options;

    if (!get().chats[id]) {
      initChatWithSystemContext(id);
    }

    const resolvedId = resolveSelectedModelId() ?? MODELS.modelIds[0];
    const model =
      resolveSelectedModel() ??
      findModelByModelId(resolvedId) ??
      (resolvedId ? { modelId: resolvedId, type: 'bedrock' as const } : undefined);

    if (!model) {
      const err = '利用可能なモデルがありません。管理者にモデル設定を確認してください。';
      console.error(err);
      addChunkToAssistantMessage(id, err);
      setLoading(id, false);
      return;
    }

    if (overrideModelType) {
      model.type = overrideModelType;
    }

    // session continuity
    if (sessionId) {
      model.sessionId = sessionId;
    }

    setLoading(id, true);

    // 停止理由をリセット
    updateStopReason(id, '');

    const chatMessages = get().chats[id].messages;

    // slice の第二引数
    // - 続きを出力の場合は undefined (最後まで)
    // - そうでない場合は -1 (Assistant のメッセージはカット)
    const sliceEndIndex = generationMode === 'continue' ? undefined : -1;

    // 最後のメッセージはアシスタントのメッセージなので、排除
    // ignoreHistory が設定されている場合は最後の会話だけ反映（コスト削減）
    let inputMessages = ignoreHistory
      ? [chatMessages[0], ...chatMessages.slice(-2, sliceEndIndex)]
      : chatMessages.slice(0, sliceEndIndex);

    // 続きを出力でアシスタントのメッセージが trailing whitespace で終了している場合以下のエラーが出る
    // final assistant content cannot end with trailing whitespace
    // Assistant のメッセージは trimEnd() で末尾の空白を排除
    if (generationMode === 'continue') {
      inputMessages = inputMessages.map((m: UnrecordedMessage, i: number) => {
        if (i === inputMessages.length - 1) {
          return {
            ...m,
            content: m.content.trimEnd(),
          };
        } else {
          return m;
        }
      });
    }

    // リトライの場合は最後のアシスタントメッセージを空白にする
    if (generationMode === 'retry') {
      set((state) => {
        const newChats = produce(state.chats, (draft) => {
          const oldAssistantMessage = draft[id].messages.pop()!;
          const newAssistantMessage: UnrecordedMessage = {
            ...oldAssistantMessage,
            content: ' ', // 空文字の場合再レンダーがされないため空白
            trace: '',
            extraData: [],
          };
          draft[id].messages.push(newAssistantMessage);
        });
        return {
          chats: newChats,
        };
      });
    }

    // メッセージの前処理（例：ログからの footnote の削除）
    if (preProcessInput) {
      inputMessages = preProcessInput(inputMessages);
    }

    // LLM へのリクエスト
    const formattedMessages = formatMessageProperties(
      inputMessages,
      uploadedFiles,
      extraData,
      base64Cache,
    );
    const injected = [knowledgeContext, webSearchContext].filter(Boolean).join('\n\n');
    if (injected) {
      const last = formattedMessages[formattedMessages.length - 1];
      if (last?.role === 'user') {
        formattedMessages[formattedMessages.length - 1] = {
          ...last,
          content: `${last.content}\n\n${injected}`,
        };
      }
    }

    const abort = new AbortController();
    streamAborts.set(id, abort);
    const stream = predictStream(
      {
        model: model,
        messages: formattedMessages,
        id: id,
      },
      abort.signal,
    );

    // Assistant の発言を更新
    let tmpChunk = '';

    try {
      for await (const chunk of stream) {
        const chunks = chunk.split('\n');

        for (const c of chunks) {
          if (c && c.length > 0) {
            const payload = JSON.parse(c) as StreamingChunk;

            if (payload.text.length > 0) {
              tmpChunk += payload.text;
            }

            if (payload.stopReason && payload.stopReason.length > 0) {
              updateStopReason(id, payload.stopReason);
            }

            // Trace
            if (payload.trace) {
              addChunkToAssistantMessage(id, '', payload.trace, model);
            }

            // SessionId
            if (payload.sessionId) {
              setSessionId(payload.sessionId);
            }
          }
        }

        // chunk は 10 文字以上でまとめて処理する
        // バッファリングしないと以下のエラーが出る
        // Maximum update depth exceeded
        if (tmpChunk.length >= 10) {
          addChunkToAssistantMessage(id, tmpChunk, undefined, model);
          tmpChunk = '';
        }
      }

      // tmpChunk に文字列が残っている場合は処理する
      if (tmpChunk.length > 0) {
        addChunkToAssistantMessage(id, tmpChunk, undefined, model);
      }
      if (abort.signal.aborted) {
        addChunkToAssistantMessage(id, '\n\n生成を中止しました。\n', undefined, model);
      }
    } catch (e) {
      if (isAbortError(e)) {
        if (tmpChunk.length > 0) {
          addChunkToAssistantMessage(id, tmpChunk, undefined, model);
          tmpChunk = '';
        }
        addChunkToAssistantMessage(id, '\n\n生成を中止しました。\n', undefined, model);
      } else {
        const msg = e instanceof Error ? e.message : String(e);
        addChunkToAssistantMessage(id, `\n[エラー] ${msg}`, undefined, model);
      }
    } finally {
      if (streamAborts.get(id) === abort) {
        streamAborts.delete(id);
      }
    }

    // メッセージの後処理（例：footnote の付与）
    if (postProcessOutput) {
      set((state) => {
        const newChats = produce(state.chats, (draft) => {
          const oldAssistantMessage = draft[id].messages.pop()!;
          const newAssistantMessage: UnrecordedMessage = {
            ...oldAssistantMessage,
            role: 'assistant',
            content: postProcessOutput(oldAssistantMessage.content),
            trace: oldAssistantMessage.trace,
            llmType: model?.modelId,
          };
          draft[id].messages.push(newAssistantMessage);
        });
        return {
          chats: newChats,
        };
      });
    }

    setLoading(id, false);

    const chatId = await createChatIfNotExist(id, get().chats[id].chat);

    // タイトルが空文字列だった場合、タイトルを予測して設定
    if (get().chats[id].chat?.title === '') {
      setPredictedTitle(id).then(() => {
        mutateListChat();
      });
    }

    const toBeRecordedMessages = addMessageIdsToUnrecordedMessages(id);

    // 続きを出力 もしくはリトライの場合は最後のアシスタントのメッセージを更新する
    if (generationMode === 'continue' || generationMode === 'retry') {
      const lastAssistantMessage: ShownMessage =
        get().chats[id].messages[get().chats[id].messages.length - 1];
      const updatedAssistantMessage: ToBeRecordedMessage = {
        createdDate: lastAssistantMessage.createdDate!,
        messageId: lastAssistantMessage.messageId!,
        usecase: lastAssistantMessage.usecase!,
        ...lastAssistantMessage,
      };
      toBeRecordedMessages.push(updatedAssistantMessage);
    }

    try {
      const { messages } = await createMessages(chatId, {
        messages: toBeRecordedMessages,
      });
      replaceMessages(id, messages);
    } catch (e) {
      // 履歴削除後も URL に古い chatId が残ると 404 になる。新規チャットへ付け替える。
      if (!isApiError(e) || e.status !== 404) {
        throw e;
      }
      const { chat: newChat } = await createChat({ usecase: id });
      set((state) => {
        const newChats = produce(state.chats, (draft) => {
          draft[id].chat = newChat;
        });
        return { chats: newChats };
      });
      const { messages } = await createMessages(newChat.chatId, {
        messages: toBeRecordedMessages,
      });
      replaceMessages(id, messages);
    }
  };

  return {
    chats: {},
    modelIds: {},
    loading: {},
    base64Cache: {},
    getModelId,
    setModelId,
    setLoading,
    init: (id: string) => {
      if (!get().chats[id]) {
        initChatWithSystemContext(id);
      }
    },
    clear: (id: string) => {
      initChatWithSystemContext(id);
    },
    restore: (id: string, messages: RecordedMessage[], chat: Chat) => {
      for (const [key, value] of Object.entries(get().chats)) {
        // 今から入れ直す枠は消さない。消すと復元のたびに状態が変わり、再描画が続く。
        if (key !== id && value.chat?.chatId === chat.chatId) {
          initChatWithSystemContext(key);
        }
      }

      initChat(id, messages, chat);
    },
    updateSystemContext: (id: string, systemContext: string) => {
      set((state) => {
        return {
          chats: produce(state.chats, (draft) => {
            const idx = draft[id].messages.findIndex((m) => m.role === 'system');
            if (idx > -1) {
              draft[id].messages[idx].content = systemContext;
            }
          }),
        };
      });
    },
    getCurrentSystemContext: (id: string) => {
      const chat = get().chats[id];

      if (chat) {
        const systemMessage = chat.messages.filter((message) => message.role === 'system')[0];

        if (systemMessage) {
          return systemMessage.content;
        }
      }

      return '';
    },
    pushMessage: (id: string, role: Role, content: string) => {
      set((state) => {
        return {
          chats: produce(state.chats, (draft) => {
            draft[id].messages.push({
              role,
              content,
            });
          }),
        };
      });
    },
    popMessage: (id: string) => {
      let ret: ShownMessage | undefined;
      set((state) => {
        ret = state.chats[id].messages[state.chats[id].messages.length - 1];
        return {
          chats: produce(state.chats, (draft) => {
            draft[id].messages.pop();
          }),
        };
      });
      return ret;
    },
    post: async (id: string, content: string, mutateListChat, options: GenerateOptions = {}) => {
      const { uploadedFiles, extraData } = options;

      try {
        if (!get().chats[id]) {
          initChatWithSystemContext(id);
        }

        const userMessage: ShownMessage = {
          role: 'user',
          content,
          messageId: newId(),
          // DDB に保存する形式で、extraData を設定する
          extraData: [
            ...(uploadedFiles?.map(
              (uploadedFile) =>
                ({
                  type: uploadedFile.type,
                  name: uploadedFile.name,
                  source: {
                    type: 's3',
                    mediaType: uploadedFile.file.type,
                    data: uploadedFile.s3Url ?? '',
                  },
                }) as ExtraData,
            ) ?? []),
            ...(extraData ?? []),
          ],
        };

        const assistantMessage: ShownMessage = {
          role: 'assistant',
          content: '',
          messageId: newId(),
        };

        // User/Assistant の発言を反映
        set((state) => {
          const newChats = produce(state.chats, (draft) => {
            if (!draft[id]) {
              draft[id] = { messages: [], stopReason: '' };
            }
            draft[id].messages.push(userMessage);
            draft[id].messages.push(assistantMessage);
          });

          return {
            chats: newChats,
          };
        });

        await generateMessage('normal', id, mutateListChat, options);
      } catch (e) {
        const msg = e instanceof Error ? e.message : String(e);
        if (get().chats[id]?.messages?.some((m) => m.role === 'assistant')) {
          addChunkToAssistantMessage(id, `\n[エラー] ${msg}`);
        }
        setLoading(id, false);
        throw e;
      }
    },

    continueGeneration: (id, mutateListChat, options) =>
      generateMessage('continue', id, mutateListChat, options),
    retryGeneration: (id, mutateListChat, options) =>
      generateMessage('retry', id, mutateListChat, options),
    getStopReason: getStopReason,
  };
});

/**
 * チャットを操作する Hooks
 * @param id 画面の URI（状態の識別に利用）
 * @param systemContext
 * @param chatId
 * @returns
 */
export const useChat = (id: string, chatId?: string) => {
  const {
    chats,
    loading,
    getModelId,
    setModelId,
    setLoading,
    init,
    clear,
    restore,
    post,
    continueGeneration,
    retryGeneration,
    updateSystemContext,
    getCurrentSystemContext,
    pushMessage,
    popMessage,
    getStopReason,
  } = useChatStore();
  const { data: messagesData, isLoading: isLoadingMessage } = useChatApi().listMessages(chatId);
  const { data: chatData, isLoading: isLoadingChat } = useChatApi().findChatById(chatId);
  const { mutate: mutateChatList } = useChatList();
  const { setSelectedModelId } = useSelectedModel();
  // モデル変更は描画のたびに新しい関数になる。依存配列に入れると、
  // 履歴の復元が再描画を呼び、その再描画がまた復元を呼んで画面全体が落ちる。
  const setSelectedModelIdRef = useRef(setSelectedModelId);
  setSelectedModelIdRef.current = setSelectedModelId;
  const restoredModelChatRef = useRef<string | undefined>(undefined);

  useEffect(() => {
    // 新規チャットの場合
    if (!chatId) {
      init(id);
    }
  }, [init, id, chatId]);

  useEffect(() => {
    // 登録済みのチャットの場合
    if (!isLoadingMessage && messagesData && !isLoadingChat && chatData) {
      restore(id, messagesData.messages, chatData.chat);
      if (chatId && restoredModelChatRef.current !== chatId) {
        restoredModelChatRef.current = chatId;
        const previous = modelIdFromMessages(messagesData.messages);
        if (previous && availableTextModelIds().includes(previous)) {
          setSelectedModelIdRef.current(previous);
        }
      }
    }
  }, [isLoadingMessage, isLoadingChat, id, chatId, messagesData, chatData, restore]);

  const filteredMessages = useMemo(() => {
    return chats[id]?.messages.filter((chat) => chat.role !== 'system') ?? [];
  }, [chats, id]);

  return {
    loading: loading[id] ?? false,
    getModelId: () => {
      return getModelId(id);
    },
    setModelId: (newModelId: string) => {
      setModelId(id, newModelId);
    },
    setLoading: (newLoading: boolean) => {
      setLoading(id, newLoading);
    },
    loadingMessages: isLoadingMessage,
    init: () => {
      init(id);
    },
    clear: () => {
      clear(id);
    },
    updateSystemContext: (systemContext: string) => {
      updateSystemContext(id, systemContext);
    },
    getCurrentSystemContext: () => {
      return getCurrentSystemContext(id);
    },
    pushMessage: (role: Role, content: string) => pushMessage(id, role, content),
    popMessage: () => popMessage(id),
    rawMessages: chats[id]?.messages ?? [],
    messages: filteredMessages,
    isEmpty: filteredMessages.length === 0,
    postChat: (content: string, options?: GenerateOptions) => {
      return post(id, content, mutateChatList, options);
    },
    continueGeneration: (options?: GenerateOptions) => {
      return continueGeneration(id, mutateChatList, options);
    },
    retryGeneration: (options?: GenerateOptions) => {
      return retryGeneration(id, mutateChatList, options);
    },
    chatTitle: chats[id]?.chat?.title,
    sessionChatId: decomposeId(chats[id]?.chat?.chatId ?? '') || undefined,
    getStopReason: () => {
      return getStopReason(id);
    },
    stopGeneration: () => {
      stopChatStream(id);
    },
  };
};
