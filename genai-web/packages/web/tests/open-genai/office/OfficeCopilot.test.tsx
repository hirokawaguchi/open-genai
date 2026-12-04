import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { OfficeCopilot } from '@/open-genai/office/OfficeCopilot';

const post = vi.hoisted(() => vi.fn());

vi.mock('@/lib/fetcher', () => ({ ApiError: Error, teamApi: { post } }));
vi.mock('@/features/chat/components/KnowledgeSelectDialog', () => ({ KnowledgeSelectDialog: () => null }));
vi.mock('@/features/chat/hooks/useWebSearchConfig', () => ({ useWebSearchConfig: () => ({ enabled: false }) }));
vi.mock('@/features/chat/knowledgeSearch', () => ({ formatKnowledgeContext: vi.fn(), searchKnowledge: vi.fn() }));
vi.mock('@/features/chat/webSearch', () => ({ formatWebSearchContext: vi.fn(), searchWeb: vi.fn() }));
vi.mock('@/open-genai/office/OfficePanes', () => ({
  DiagramPane: () => null,
  LedgerPane: () => null,
  PicturePane: () => null,
}));

const makeChat = () => {
  const iframe = document.createElement('iframe');
  document.body.append(iframe);
  const target = iframe.contentWindow!;
  const officeTool = vi.spyOn(target, 'postMessage').mockImplementation((request) => {
    if (request.name !== 'docx_get_selection') return;
    queueMicrotask(() => {
      window.dispatchEvent(new MessageEvent('message', {
        origin: window.location.origin,
        source: target,
        data: { source: 'ibisoffice', type: 'tool-result', id: request.id, result: '{"selected":false}' },
      }));
    });
  });
  const iframeRef = { current: iframe };
  const view = (revision: number) => (
    <OfficeCopilot appId='office-word' iframeRef={iframeRef} documentRevision={revision} />
  );
  const { rerender } = render(view(0));
  const user = userEvent.setup();
  return {
    officeTool,
    user,
    replaceDocument: () => rerender(view(1)),
    send: async (text: string) => {
      await user.type(screen.getByRole('textbox'), text);
      await user.click(screen.getByRole('button', { name: '送信' }));
    },
  };
};

afterEach(() => {
  vi.resetAllMocks();
  document.querySelectorAll('iframe').forEach((iframe) => iframe.remove());
});

describe('Office chat history', () => {
  it('keeps history on pane close and discards draft and approval on manual clear', async () => {
    post.mockResolvedValue({
      data: { kind: 'cell_edit', name: 'docx_set_table_cell', arguments: {}, text: '変更の案' },
    });
    const { user, send, officeTool } = makeChat();
    await send('前の話題');
    await screen.findByText('変更の案');
    await user.click(screen.getByRole('button', { name: '閉じる' }));
    await user.click(screen.getByRole('button', { name: 'チャット' }));
    expect(screen.getByText('前の話題')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'はい' })).toBeTruthy();

    await user.type(screen.getByRole('textbox'), '送信前の指示');
    await user.click(screen.getByRole('button', { name: '履歴をクリア' }));
    expect(screen.queryByText('前の話題')).toBeNull();
    expect(screen.queryByRole('button', { name: 'はい' })).toBeNull();
    expect((screen.getByRole('textbox') as HTMLTextAreaElement).value).toBe('');
    expect(officeTool.mock.calls.map(([request]) => request.name)).toEqual(['docx_get_selection']);
  });

  it('drops an in-flight reply and its tool when the document changes in the same iframe', async () => {
    const previous = Promise.withResolvers<object>();
    post.mockReturnValueOnce(previous.promise);
    post.mockImplementationOnce(async (_path, payload) => {
      expect(payload.messages).toEqual([{ role: 'user', content: '次の指示' }]);
      return { data: { kind: 'message', text: '次の文書への回答' } };
    });
    const { officeTool, send, replaceDocument } = makeChat();
    await send('前の文書への指示');
    await waitFor(() => {
      expect(post).toHaveBeenCalledTimes(1);
    });

    replaceDocument();
    expect(screen.queryByText('前の文書への指示')).toBeNull();
    await act(async () => previous.resolve({ data: { kind: 'tool', name: 'docx_write_draft', arguments: {} } }));
    expect(officeTool.mock.calls.map(([request]) => request.name)).toEqual(['docx_get_selection']);

    await send('次の指示');
    await screen.findByText('次の文書への回答');
    expect(post).toHaveBeenCalledTimes(2);
  });
});
