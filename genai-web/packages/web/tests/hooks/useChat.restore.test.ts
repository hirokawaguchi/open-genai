import { renderHook } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useChat } from '@/hooks/useChat';

const { listResult, chatResult } = vi.hoisted(() => {
  const messages = [
    {
      role: 'user' as const,
      content: 'TEST',
      messageId: 'm1',
      createdDate: '1796688536668',
      usecase: '/chat',
      llmType: 'gemini-3.6-flash',
    },
  ];
  const chat = {
    chatId: 'chat#abc',
    id: 'chat#abc',
    title: 'TEST',
    usecase: '/chat',
    createdDate: '1796688536504',
    updatedDate: '1796688536684',
  };
  return {
    listResult: { data: { messages }, isLoading: false },
    chatResult: { data: { chat }, isLoading: false },
  };
});

vi.mock('@/hooks/useChatApi', () => ({
  useChatApi: () => ({
    listMessages: () => listResult,
    findChatById: () => chatResult,
  }),
}));

vi.mock('@/hooks/useChatList', () => ({
  useChatList: () => ({
    mutate: vi.fn(),
  }),
}));

// 実装と同じく、描画のたびに別の関数を返す。
vi.mock('@/hooks/useSelectedModel', () => ({
  useSelectedModel: () => ({
    selectedModelId: '',
    availableModelIds: [],
    setSelectedModelId: () => undefined,
  }),
}));

describe('useChat restore', () => {
  it('保存済みチャットを開いても描画が終わらないループにならない', () => {
    let renders = 0;
    const { result } = renderHook(() => {
      renders += 1;
      return useChat('/chat', 'abc');
    });

    expect(renders).toBeLessThan(20);
    expect(result.current.messages.map((message) => message.content)).toEqual(['TEST']);
  });
});
