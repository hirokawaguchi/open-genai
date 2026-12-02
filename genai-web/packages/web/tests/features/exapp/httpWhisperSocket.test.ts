import { afterEach, describe, expect, it, vi } from 'vitest';
import { HttpWhisperSocket, type WhisperHttpTransport } from '@/features/exapp/httpWhisperSocket';

const SESSION = 'a'.repeat(32);

const openedTransport = (posted: { path: string; body: unknown }[]): WhisperHttpTransport => ({
  post: async (path, body) => {
    posted.push({ path, body });
    if (path === 'whisper/live/sessions') {
      return { data: { sessionId: SESSION }, status: 200 };
    }
    return { data: {}, status: 204 };
  },
  get: () => new Promise(() => undefined),
});

describe('HttpWhisperSocket', () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it('opens a session and posts later messages together', async () => {
    const posted: { path: string; body: unknown }[] = [];
    const socket = new HttpWhisperSocket('ja', '  案件  ', openedTransport(posted));
    socket.start();
    await vi.waitFor(() => expect(socket.readyState).toBe(WebSocket.OPEN));
    expect(posted[0]).toEqual({
      path: 'whisper/live/sessions',
      body: { language: 'ja', caseTitle: '案件' },
    });
    vi.useFakeTimers();
    socket.send(JSON.stringify({ type: 'audio', audio: 'YQ==' }));
    socket.send(JSON.stringify({ type: 'commit' }));
    await vi.advanceTimersByTimeAsync(40);
    expect(posted[1]).toEqual({
      path: `whisper/live/sessions/${SESSION}/input`,
      body: {
        messages: [{ type: 'audio', audio: 'YQ==' }, { type: 'commit' }],
      },
    });
    socket.close();
  });

  it('dispatches transcripts from the stream', async () => {
    let release: (value: { data: { messages: unknown[] }; status: number }) => void = () =>
      undefined;
    const transport: WhisperHttpTransport = {
      post: async () => ({ data: { sessionId: SESSION }, status: 200 }),
      get: () =>
        new Promise((resolve) => {
          release = resolve;
        }),
    };
    const socket = new HttpWhisperSocket('auto', '', transport);
    const messages: string[] = [];
    socket.onmessage = (event) => {
      messages.push(String(event.data));
    };
    socket.start();
    await vi.waitFor(() => expect(socket.readyState).toBe(WebSocket.OPEN));
    release({ data: { messages: [{ type: 'ready' }] }, status: 200 });
    await vi.waitFor(() => expect(messages).toEqual(['{"type":"ready"}']));
    socket.close();
  });

  it('closes quietly after transcripts when the session ends', async () => {
    let calls = 0;
    const transport: WhisperHttpTransport = {
      post: async () => ({ data: { sessionId: SESSION }, status: 200 }),
      get: async () => {
        calls += 1;
        if (calls === 1) {
          return { data: { messages: [{ type: 'saved', createdDate: '1' }] }, status: 200 };
        }
        throw { status: 410, data: { error: 'マイクの文字起こしが切れました' } };
      },
    };
    const socket = new HttpWhisperSocket('auto', '', transport);
    let failed = false;
    let closed = false;
    socket.onerror = () => {
      failed = true;
    };
    socket.onclose = () => {
      closed = true;
    };
    socket.start();
    await vi.waitFor(() => expect(closed).toBe(true));
    expect(failed).toBe(false);
    expect(socket.readyState).toBe(WebSocket.CLOSED);
  });

  it('reports a refused session', async () => {
    const transport: WhisperHttpTransport = {
      post: async () => {
        throw { status: 403, data: { error: 'この棟ではマイクの文字起こしを利用できません。' } };
      },
      get: () => new Promise(() => undefined),
    };
    const socket = new HttpWhisperSocket('auto', '', transport);
    const messages: string[] = [];
    socket.onmessage = (event) => {
      messages.push(String(event.data));
    };
    socket.start();
    await vi.waitFor(() => expect(messages).toHaveLength(1));
    expect(messages[0]).toContain('この棟ではマイクの文字起こしを利用できません。');
    expect(socket.readyState).toBe(WebSocket.CLOSED);
  });
});
