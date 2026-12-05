import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { createMemoryRouter, RouterProvider } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { forgetRememberedOfficeFile, readRememberedOfficeFile, stageOfficeFile } from '@/open-genai/office/handoff';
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
  forgetRememberedOfficeFile: vi.fn(),
  readRememberedOfficeFile: vi.fn(),
  stageOfficeFile: vi.fn(),
}));
vi.mock('@/open-genai/office/OfficeCopilot', () => ({
  OfficeCopilot: ({ documentRevision, onRowDeleted }: {
    documentRevision: number;
    onRowDeleted: (row: string) => void;
  }) => (
    <>
      <output aria-label='チャットの文書番号'>{documentRevision}</output>
      <button onClick={() => onRowDeleted('stock')}>編集中の行を削除</button>
      <button onClick={() => onRowDeleted('other')}>別の行を削除</button>
    </>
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
    vi.mocked(forgetRememberedOfficeFile).mockResolvedValue(undefined);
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
    expect(stageOfficeFile).toHaveBeenCalledWith('在庫.xlsx', new Uint8Array([2]));

    const beforeSave = revision();
    save(opened, '在庫.xlsx');
    await waitFor(() => {
      expect(new URLSearchParams(router.state.location.search).get('file')).toBe('saved');
    });
    expect(await frame('表計算')).toBe(opened);
    expect(revision()).toBe(beforeSave);
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it.each(OFFICE_APPS)('does not restore a deleted $label row or its local copy', async (app) => {
    writeOfficeBinding(app.id, 'deleted', 'old');
    api.get.mockResolvedValue({ data: {
      deleted_at: '2026-01-05T00:00:00Z',
      files: [{ file_id: 'old', name: app.template }],
    } });
    vi.mocked(readRememberedOfficeFile).mockResolvedValue({ name: app.template, bytes: new Uint8Array([4]) });
    const router = renderOffice(app.path);

    expect(source(await frame(app.label)).get('open')).toBe(`/office-ui/templates/${app.template}`);
    expect(router.state.location.search).toBe('?fresh=1');
    expect(api.getBlob).not.toHaveBeenCalled();
    expect(stageOfficeFile).not.toHaveBeenCalled();
    expect(readRememberedOfficeFile).not.toHaveBeenCalled();
    expect(forgetRememberedOfficeFile).toHaveBeenCalledWith(app.id);
    expect(readOfficeBinding(app.id)).toBeNull();
  });

  it('only closes the current document on deletion and does not restore it after switching back', async () => {
    api.get.mockResolvedValue({ data: { files: [{ file_id: 'book', name: '在庫.xlsx' }] } });
    api.getBlob.mockResolvedValue({ blob: { arrayBuffer: async () => new ArrayBuffer(1) } });
    const saved = Promise.withResolvers<{ data: { id: string; files: { file_id: string; role: string }[] } }>();
    api.putBinary.mockReturnValue(saved.promise);
    writeOfficeBinding('office-word', 'stock', 'doc');
    writeOfficeBinding('office-powerpoint', 'other', 'slides');
    const router = renderOffice('/office/excel?local=1&row=stock&file=book&bound=1');
    const opened = await frame('表計算');
    fireEvent.click(screen.getByText('別の行を削除'));
    expect(source(opened).get('local')).toBe('1');
    expect(readOfficeBinding('office-powerpoint')).toBeNull();
    expect(readOfficeBinding('office-word')?.rowId).toBe('stock');

    save(opened, '在庫.xlsx');
    fireEvent.click(screen.getByText('編集中の行を削除'));
    await act(async () => saved.resolve({ data: { id: 'stock', files: [{ file_id: 'version', role: 'body' }] } }));
    expect(source(await frame('表計算')).get('open')).toBe('/office-ui/templates/workbook.xlsx');
    expect(router.state.location.search).toBe('?fresh=1');
    expect(readOfficeBinding('office-excel')).toBeNull();
    expect(readOfficeBinding('office-word')).toBeNull();
    await act(() => router.navigate('/office/word'));
    await act(() => router.navigate('/office/excel'));
    expect(source(await frame('表計算')).get('open')).toBe('/office-ui/templates/workbook.xlsx');
    expect(api.get).toHaveBeenCalledTimes(1);
  });

  it('opens a template for an obsolete explicit link, but keeps bindings on transient errors', async () => {
    api.get.mockRejectedValueOnce(Object.assign(new Error(), { status: 400, data: { error: '行が見つかりません' } }));
    api.get.mockRejectedValueOnce(Object.assign(new Error(), { status: 503 }));
    writeOfficeBinding('office-powerpoint', 'valid', 'file');
    const router = renderOffice('/office/word?local=1&row=gone&file=old');
    expect(source(await frame('文書')).get('open')).toBe('/office-ui/templates/document.docx');
    expect(router.state.location.search).toBe('?fresh=1');

    await act(() => router.navigate('/office/powerpoint'));
    await screen.findByText('ファイルを開けませんでした');
    expect(readOfficeBinding('office-powerpoint')?.rowId).toBe('valid');
  });

  it('revalidates an attachment on a later visit without binding saves to the source row', async () => {
    api.get.mockResolvedValue({ data: { files: [{ file_id: 'note', name: '添付.docx' }] } });
    api.getBlob.mockResolvedValue({ blob: { arrayBuffer: async () => new ArrayBuffer(1) } });
    api.putBinary.mockResolvedValue({ data: { id: 'new-row', files: [{ file_id: 'body', role: 'body' }] } });
    const router = renderOffice('/office/word?local=1&row=source&file=note');
    await frame('文書');
    expect(readOfficeBinding('office-word')).toMatchObject({ rowId: 'source', bound: false });
    await act(() => router.navigate('/office/excel'));
    await act(() => router.navigate('/office/word'));
    save(await frame('文書'), '添付.docx');
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(api.putBinary).toHaveBeenCalledWith('ledger/office/files?name=%E6%B7%BB%E4%BB%98.docx',
      expect.any(Blob), expect.any(Object));
    await waitFor(() => expect(readOfficeBinding('office-word')?.rowId).toBe('new-row'));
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
