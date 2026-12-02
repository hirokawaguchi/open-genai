import { teamApi } from '@/lib/fetcher';

const FLUSH_MS = 40;

type StreamBody = { messages?: unknown[] };
type OpenBody = { sessionId?: string };

export type WhisperHttpTransport = {
  post: (path: string, body: unknown) => Promise<{ data: OpenBody; status: number }>;
  get: (path: string) => Promise<{ data: StreamBody | undefined; status: number }>;
};

/**
 * WebSocket の代わり。セッションを開いたあと、音声は POST し、文字起こしは GET で取る。
 * 画面の HTTP 中継と同じく、Upgrade が庁内プロキシで落ちても往復できる。
 */
export class HttpWhisperSocket {
  readyState: number = WebSocket.CONNECTING;
  onopen: ((ev: Event) => void) | null = null;
  onmessage: ((ev: MessageEvent) => void) | null = null;
  onerror: ((ev: Event) => void) | null = null;
  onclose: ((ev: Event) => void) | null = null;

  private sessionId = '';
  private queued: string[] = [];
  private timer: ReturnType<typeof setTimeout> | null = null;
  private flushing = false;
  private flushAgain = false;
  private stopped = false;
  private sawMessage = false;

  constructor(
    private readonly language: string,
    private readonly caseTitle: string,
    private readonly transport: WhisperHttpTransport,
  ) {}

  start(): void {
    void this.open();
  }

  send(data: string): void {
    if (this.readyState !== WebSocket.OPEN || this.stopped) {
      return;
    }
    this.queued.push(data);
    if (this.timer === null) {
      this.timer = setTimeout(() => {
        this.timer = null;
        void this.flush();
      }, FLUSH_MS);
    }
  }

  close(): void {
    if (this.stopped) {
      return;
    }
    const pending = this.queued.splice(0);
    this.stopped = true;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    if (this.sessionId && pending.length > 0) {
      void this.transport
        .post(this.inputPath(), { messages: pending.map((item) => JSON.parse(item) as unknown) })
        .catch(() => undefined);
    }
    this.finish();
  }

  private inputPath(): string {
    return `whisper/live/sessions/${encodeURIComponent(this.sessionId)}/input`;
  }

  private async open(): Promise<void> {
    let sessionId = '';
    try {
      const response = await this.transport.post('whisper/live/sessions', {
        language: this.language,
        ...(this.caseTitle.trim() ? { caseTitle: this.caseTitle.trim() } : {}),
      });
      sessionId = response.data.sessionId ?? '';
    } catch (error) {
      if (!this.stopped) {
        this.fail(error);
      }
      return;
    }
    if (!/^[0-9a-f]{32}$/.test(sessionId)) {
      if (!this.stopped) {
        this.fail(new Error('session'));
      }
      return;
    }
    this.sessionId = sessionId;
    if (this.stopped) {
      void this.transport
        .post(this.inputPath(), { messages: [{ type: 'stop' }] })
        .catch(() => undefined);
      return;
    }
    this.readyState = WebSocket.OPEN;
    this.onopen?.(new Event('open'));
    void this.poll();
  }

  private async flush(): Promise<void> {
    if (this.flushing) {
      this.flushAgain = true;
      return;
    }
    this.flushing = true;
    try {
      do {
        this.flushAgain = false;
        const raw = this.queued.splice(0);
        if (raw.length === 0 || this.stopped || !this.sessionId) {
          break;
        }
        let messages: unknown[];
        try {
          messages = raw.map((item) => JSON.parse(item) as unknown);
        } catch {
          this.fail(new Error('payload'));
          return;
        }
        try {
          await this.transport.post(this.inputPath(), { messages });
        } catch (error) {
          if (!this.stopped) {
            this.fail(error);
          }
          return;
        }
      } while (this.flushAgain && !this.stopped);
    } finally {
      this.flushing = false;
    }
  }

  private async poll(): Promise<void> {
    while (!this.stopped) {
      const started = Date.now();
      let response: { data: StreamBody | undefined; status: number };
      try {
        response = await this.transport.get(
          `whisper/live/sessions/${encodeURIComponent(this.sessionId)}/stream`,
        );
      } catch (error) {
        if (this.stopped) {
          return;
        }
        if (statusOf(error) === 410 && this.sawMessage) {
          this.finish();
          return;
        }
        this.fail(error);
        return;
      }
      if (this.stopped) {
        return;
      }
      const messages = response.status === 204 ? [] : (response.data?.messages ?? []);
      if (messages.length === 0) {
        if (Date.now() - started < 50) {
          await new Promise((resolve) => setTimeout(resolve, 200));
        }
        continue;
      }
      for (const message of messages) {
        if (this.stopped) {
          return;
        }
        this.sawMessage = true;
        this.onmessage?.(new MessageEvent('message', { data: JSON.stringify(message) }));
      }
    }
  }

  private fail(error: unknown): void {
    const data =
      error !== null && typeof error === 'object' && 'data' in error
        ? (error as { data?: { error?: unknown } }).data
        : undefined;
    const message = typeof data?.error === 'string' ? data.error : '';
    if (message) {
      this.onmessage?.(
        new MessageEvent('message', {
          data: JSON.stringify({ type: 'error', message }),
        }),
      );
      this.finish();
      return;
    }
    this.onerror?.(new Event('error'));
    this.finish();
  }

  private finish(): void {
    if (this.readyState === WebSocket.CLOSED) {
      return;
    }
    this.stopped = true;
    this.readyState = WebSocket.CLOSED;
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.onclose?.(new Event('close'));
  }
}

const statusOf = (error: unknown): number => {
  if (error !== null && typeof error === 'object' && 'status' in error) {
    return Number((error as { status: unknown }).status);
  }
  return 0;
};

export const createHttpWhisperSocket = (language: string, caseTitle: string): HttpWhisperSocket =>
  new HttpWhisperSocket(language, caseTitle, {
    post: (path, body) => teamApi.post(path, body),
    get: (path) => teamApi.get(path),
  });
