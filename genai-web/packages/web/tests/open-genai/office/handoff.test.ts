import { afterEach, expect, it, vi } from 'vitest';
import { readRememberedOfficeFile } from '@/open-genai/office/handoff';

afterEach(() => vi.unstubAllGlobals());

it('does not restore legacy bytes that could belong to a deleted ledger row', async () => {
  const legacy = { name: '旧ファイル.docx', bytes: new Uint8Array([1]) };
  const local = { name: '手渡し.docx', bytes: new Uint8Array([2]) };
  const records = new Map([
    ['last:office-word', legacy],
    ['last-local:office-excel', local],
  ]);
  const get = vi.fn((key: string) => {
    const request = { result: records.get(key), onsuccess: () => {} };
    queueMicrotask(() => request.onsuccess());
    return request;
  });
  vi.stubGlobal('indexedDB', { open: () => {
    const request = {
      result: { transaction: () => ({ objectStore: () => ({ get }) }), close: vi.fn() },
      onsuccess: () => {},
    };
    queueMicrotask(() => request.onsuccess());
    return request;
  } });

  await expect(readRememberedOfficeFile('office-word')).resolves.toBeNull();
  await expect(readRememberedOfficeFile('office-excel')).resolves.toEqual(local);
  expect(get.mock.calls.map(([key]) => key)).toEqual(['last-local:office-word', 'last-local:office-excel']);
});
