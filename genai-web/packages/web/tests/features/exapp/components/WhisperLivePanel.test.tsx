import { act, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WhisperLivePanel } from '../../../../src/features/exapp/components/WhisperLivePanel';

vi.mock('../../../../src/lib/fetcher', () => ({
  teamApi: {
    get: vi.fn().mockResolvedValue({ data: { enabled: true } }),
  },
}));

const flushConfig = async () => {
  await act(async () => {
    await Promise.resolve();
  });
};

describe('WhisperLivePanel transcript box', () => {
  const metrics = { scrollTop: 0, scrollHeight: 0, clientHeight: 0 };
  const proto = HTMLElement.prototype;
  const original = {
    scrollTop: Object.getOwnPropertyDescriptor(proto, 'scrollTop'),
    scrollHeight: Object.getOwnPropertyDescriptor(proto, 'scrollHeight'),
    clientHeight: Object.getOwnPropertyDescriptor(proto, 'clientHeight'),
  };

  afterEach(() => {
    for (const [key, descriptor] of Object.entries(original)) {
      if (descriptor) {
        Object.defineProperty(proto, key, descriptor);
      }
    }
  });

  const stubMetrics = () => {
    Object.defineProperty(proto, 'scrollTop', {
      configurable: true,
      get() {
        return metrics.scrollTop;
      },
      set(value: number) {
        metrics.scrollTop = value;
      },
    });
    Object.defineProperty(proto, 'scrollHeight', {
      configurable: true,
      get() {
        return metrics.scrollHeight;
      },
    });
    Object.defineProperty(proto, 'clientHeight', {
      configurable: true,
      get() {
        return metrics.clientHeight;
      },
    });
  };

  it('埋め込み時は欄の中でスクロールできる', async () => {
    metrics.scrollTop = 0;
    metrics.scrollHeight = 40;
    metrics.clientHeight = 120;
    stubMetrics();
    const { getByLabelText } = render(
      <WhisperLivePanel teamId='team-1' exAppId='app-1' shown embedded language='ja' />,
    );
    await flushConfig();
    const box = getByLabelText('文字起こし');
    expect(box.className).toContain('overflow-y-auto');
    expect(box.className).toContain('min-h-0');
    expect(box.tagName).toBe('PRE');
  });

  it('単体表示でも高さの上限を超えたらスクロールできる', async () => {
    const { getByLabelText } = render(<WhisperLivePanel teamId='team-1' exAppId='app-1' shown />);
    await flushConfig();
    const box = getByLabelText('文字起こし');
    expect(box.className).toContain('overflow-y-auto');
    expect(box.className).toContain('max-h-80');
  });

  it('欄より長い文字起こしは下端へ寄せる', async () => {
    metrics.scrollTop = 0;
    metrics.scrollHeight = 500;
    metrics.clientHeight = 120;
    stubMetrics();
    render(<WhisperLivePanel teamId='team-1' exAppId='app-1' shown embedded language='ja' />);
    await flushConfig();
    expect(metrics.scrollTop).toBe(500);
  });
});
