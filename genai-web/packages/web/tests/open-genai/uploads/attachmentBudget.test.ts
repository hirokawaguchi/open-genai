import { describe, expect, it } from 'vitest';
import {
  ATTACHMENT_BODY_BUDGET_BYTES,
  attachmentBodyTooLarge,
  base64EncodedBytes,
} from '@/open-genai/uploads/attachmentBudget';

describe('attachmentBodyTooLarge', () => {
  it('allows one 100MB file after base64 expansion', () => {
    expect(attachmentBodyTooLarge([100_000_000])).toBe(false);
    expect(base64EncodedBytes(100_000_000)).toBeLessThan(ATTACHMENT_BODY_BUDGET_BYTES);
  });

  it('rejects several 100MB files that would pass the proxy limit', () => {
    expect(attachmentBodyTooLarge([100_000_000, 100_000_000])).toBe(true);
  });

  it('allows several small files', () => {
    expect(attachmentBodyTooLarge([20_000_000, 20_000_000, 20_000_000])).toBe(false);
  });
});
