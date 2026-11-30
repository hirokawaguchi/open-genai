import { describe, expect, it } from 'vitest';
import { micStartError } from '@/features/exapp/whisperMicError';

describe('micStartError', () => {
  it('explains a denied permission', () => {
    expect(micStartError({ name: 'NotAllowedError' })).toContain('許可');
  });

  it('explains a missing device', () => {
    expect(micStartError({ name: 'NotFoundError' })).toContain('見つかりません');
  });

  it('explains a busy device', () => {
    expect(micStartError({ name: 'NotReadableError' })).toContain('使用中');
  });

  it('keeps a generic message for an unknown failure', () => {
    expect(micStartError({ name: 'AbortError' })).toBe(
      'マイクを利用できません。ブラウザの許可を確認してください。',
    );
  });
});
