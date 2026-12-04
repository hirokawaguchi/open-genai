import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { readRememberedOfficeFile, stageOfficeFile } from '@/open-genai/office/handoff';
import { OFFICE_APPS } from '@/open-genai/office/kinds';
import { readOfficeBinding, writeOfficeBinding } from '@/open-genai/office/lastDocument';
import { OfficePage } from '@/open-genai/office/OfficePage';

const api = vi.hoisted(() => ({ get: vi.fn(), getBlob: vi.fn(), putBinary: vi.fn() }));

vi.mock('@/components/PageTitle', () => ({ PageTitle: () => null }));
vi.mock('@/features/exapp/hooks/useRegisteredAppMeta', () => ({
  useRegisteredAppMeta: (_team: string, _app: string, label: string) => ({ documentTitle: label }),
}));
vi.mock('@/features/exapp/hooks/useDownloadArtifactCarrier', () => ({
  useDownloadArtifactCarrier: () => ({ downloadCarrier: vi.fn() }),
}));
vi.mock('@/lib/fetcher', () => ({ ApiError: Error, teamApi: api }));
vi.mock('@/open-genai/ledger/useLedger', () => ({ ledgerError: (_error: unknown, fallback: string) => fallback }));
vi.mock('@/open-genai/office/handoff', () => ({
  readRememberedOfficeFile: vi.fn(),
  stageOfficeFile: vi.fn(),
}));
vi.mock('@/open-genai/office/OfficeCopilot', () => ({
  OfficeCopilot: ({ documentRevision }: { documentRevision: number }) => (
    <output aria-label='チャットの文書番号'>{documentRevision}</output>
  ),
}));
vi.mock('@/open-genai/office/useOffice', () => ({
  useOfficeConfig: () => ({ enabled: true, isLoading: false, delivery: 'open' }),
}));

const renderOffice = (initialPath: string) => {
  const router = createMemoryRouter(
    OFFICE_APPS.map((app) => ({ path: app.path, element: <OfficePage appId={app.id} /> })),
    { initialEntries: [initialPath] },
  );
  render(<RouterProvider router={router} />);
  return router;
};

const frame = async (label: string) => (await screen.findByTitle(label)) as HTMLIFrameElement;
const source = (iframe: HTMLIFrameElement) => new URL(iframe.src).searchParams;
const revision = () => Number(screen.getByLabelText('チャットの文書番号').textContent);
const tellOfficePage = (iframe: HTMLIFrameElement, data: object) =>
  act(() => {
    window.dispatchEvent(new MessageEvent('message', {
      origin: window.location.origin,
      source: iframe.contentWindow,
      data: { source: 'ibisoffice', ...data },
    }));
  });
const save = (iframe: HTMLIFrameElement, name: string) =>
  tellOfficePage(iframe, { type: 'save', name, bytes: new ArrayBuffer(1) });

describe('Office route changes', () => {
  beforeEach(() => {
    sessionStorage.clear();
    vi.resetAllMocks();
    vi.mocked(readRememberedOfficeFile).mockResolvedValue(null);
    vi.mocked(stageOfficeFile).mockResolvedValue(undefined);
  });

  it('switches from a remembered Word file to the Excel and PowerPoint templates and back', async () => {
    const word = { name: '持ち出し表.docx', bytes: new Uint8Array([1]) };
    vi.mocked(readRememberedOfficeFile).mockImplementation(async (appId) =>
      appId === 'office-word' ? word : null,
    );
    const router = renderOffice('/office/word');
    const wordFrame = await frame('文書');
    expect(source(wordFrame).get('local')).toBe('1');

    await act(() => router.navigate('/office/excel'));
    const excelFrame = await frame('表計算');
    expect(source(excelFrame).get('local')).toBeNull();
    expect(source(excelFrame).get('open')).toBe('/office-ui/templates/workbook.xlsx');
    expect(excelFrame).not.toBe(wordFrame);

    await act(() => router.navigate('/office/powerpoint'));
    const slidesFrame = await frame('スライド');
    expect(slidesFrame).not.toBe(excelFrame);
    expect(source(slidesFrame).get('open')).toBe('/office-ui/templates/presentation.pptx');

    await act(() => router.navigate('/office/word'));
    const restored = await frame('文書');
    expect(source(restored).get('local')).toBe('1');
    expect(stageOfficeFile).toHaveBeenLastCalledWith(word.name, word.bytes);
  });

  it('opens a ledger file from a template without reloading the iframe on subsequent saves', async () => {
    api.get.mockResolvedValue({ data: { files: [{ file_id: 'book', name: '在庫.xlsx' }] } });
    api.getBlob.mockResolvedValue({ blob: { arrayBuffer: async () => new Uint8Array([2]).buffer } });
    api.putBinary.mockResolvedValue({ data: { id: 'stock', files: [{ file_id: 'saved', role: 'body' }] } });
    const router = renderOffice('/office/excel');
    const initial = await frame('表計算');
    expect(source(initial).get('open')).toBe('/office-ui/templates/workbook.xlsx');

    await act(() => router.navigate('/office/excel?local=1&row=stock&file=book&bound=1'));
    const opened = await frame('表計算');
    expect(source(opened).get('local')).toBe('1');
    expect(stageOfficeFile).toHaveBeenCalledWith('在庫.xlsx', new Uint8Array([2]), 'office-excel');

    const beforeSave = revision();
    save(opened, '在庫.xlsx');
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('file')).toBe('saved');
    });
    expect(await frame('表計算')).toBe(opened);
    expect(revision()).toBe(beforeSave);
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('resets the chat on an iframe load or an in-place document change, but not on unrelated events', async () => {
    renderOffice('/office/word');
    const iframe = await frame('文書');
    const initial = revision();
    tellOfficePage(iframe, { type: 'tool-result' });
    expect(revision()).toBe(initial);
    tellOfficePage(iframe, { type: 'document-changed' });
    expect(revision()).toBe(initial + 1);
    tellOfficePage(iframe, { type: 'new', name: 'docx' });
    expect(revision()).toBe(initial + 2);
    fireEvent.load(iframe);
    expect(revision()).toBe(initial + 3);
    expect(await frame('文書')).toBe(iframe);
  });

  it('does not stage a ledger download that finishes after navigating to another app', async () => {
    writeOfficeBinding('office-word', 'word-row', 'word-file');
    const blob = Promise.withResolvers<{ blob: { arrayBuffer: () => Promise<ArrayBuffer> } }>();
    api.get.mockResolvedValue({ data: { files: [{ file_id: 'word-file', name: '手続.docx' }] } });
    api.getBlob.mockReturnValue(blob.promise);
    const router = renderOffice('/office/word');
    await waitFor(() => {
      expect(api.getBlob).toHaveBeenCalledWith('ledger/rows/word-row/files/word-file');
    });

    await act(() => router.navigate('/office/powerpoint'));
    expect(source(await frame('スライド')).get('open')).toBe('/office-ui/templates/presentation.pptx');
    await act(async () => blob.resolve({ blob: { arrayBuffer: async () => new ArrayBuffer(1) } }));
    expect(stageOfficeFile).not.toHaveBeenCalled();
  });

  it('remembers a save that finishes after an app switch without changing the new app URL', async () => {
    const saved = Promise.withResolvers<{ data: { id: string; files: { file_id: string; role: string }[] } }>();
    api.putBinary.mockReturnValue(saved.promise);
    const router = renderOffice('/office/word');
    save(await frame('文書'), '手続.docx');
    expect(api.putBinary).toHaveBeenCalledTimes(1);

    await act(() => router.navigate('/office/excel'));
    await act(async () => saved.resolve({ data: { id: 'word-row', files: [{ file_id: 'saved', role: 'body' }] } }));

    expect(router.state.location.pathname).toBe('/office/excel');
    expect(router.state.location.search).toBe('');
    expect(source(await frame('表計算')).get('open')).toBe('/office-ui/templates/workbook.xlsx');
    expect(readOfficeBinding('office-word')).toMatchObject({ rowId: 'word-row', fileId: 'saved' });
  });
});
