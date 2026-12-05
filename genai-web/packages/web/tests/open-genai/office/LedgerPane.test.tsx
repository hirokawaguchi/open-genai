import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LedgerPane } from '@/open-genai/office/OfficePanes';

const mocks = vi.hoisted(() => ({ post: vi.fn(), mutate: vi.fn() }));
vi.mock('@/lib/fetcher', () => ({ teamApi: { post: mocks.post } }));
vi.mock('swr', () => ({ useSWRConfig: () => ({ mutate: mocks.mutate }) }));
vi.mock('mermaid', () => ({ default: {} }));
vi.mock('@/features/generate-image/hooks/useGenerateImage', () => ({ useGenerateImage: vi.fn() }));
vi.mock('@/open-genai/ledger/useLedger', () => ({
  ledgerError: (_error: unknown, fallback: string) => fallback,
  useLedgerConfig: () => ({ config: { enabled: true } }),
  useLedgers: () => ({ data: { ledgers: [{ id: 'office', source_key: 'office' }] } }),
  useLedgerRows: () => ({ data: { rows: [{ id: 'row', files: [{ file_id: 'file', name: '手続.docx', role: 'body' }] }] } }),
}));
vi.mock('@/components/ui/CustomDialog', () => ({
  CustomDialog: ({ isOpen, children }: { isOpen: boolean; children: ReactNode }) => isOpen ? <>{children}</> : null,
  CustomDialogPanel: ({ children }: { children: ReactNode }) => children,
  CustomDialogHeader: ({ children }: { children: ReactNode }) => children,
  CustomDialogBody: ({ children }: { children: ReactNode }) => children,
}));

const requestDelete = () => {
  const onRowDeleted = vi.fn();
  render(<MemoryRouter><LedgerPane appId='office-word' onRowDeleted={onRowDeleted} /></MemoryRouter>);
  fireEvent.click(screen.getByRole('button', { name: '手続.docxを削除' }));
  fireEvent.click(screen.getByRole('button', { name: '削除' }));
  return onRowDeleted;
};

describe('Office ledger deletion', () => {
  beforeEach(() => vi.resetAllMocks());

  it('notifies the editor after deletion even when list revalidation fails', async () => {
    mocks.post.mockResolvedValue({});
    mocks.mutate.mockRejectedValue(new Error('offline'));
    const onRowDeleted = requestDelete();
    await waitFor(() => expect(onRowDeleted).toHaveBeenCalledWith('row'));
    expect(mocks.post).toHaveBeenCalledWith('ledger/rows/row/delete');
    expect(mocks.mutate).toHaveBeenCalledWith('ledger/ledgers/office/rows?mine=1&limit=200', expect.any(Function));
    const updateRows = mocks.mutate.mock.calls[0][1];
    expect(updateRows({ rows: [{ id: 'row' }, { id: 'other' }] }).rows).toEqual([{ id: 'other' }]);
    expect(screen.queryByText('削除できませんでした。')).toBeNull();
  });

  it('leaves the editor alone if deletion fails', async () => {
    mocks.post.mockRejectedValue(new Error('offline'));
    const onRowDeleted = requestDelete();
    await screen.findByText('削除できませんでした。');
    expect(onRowDeleted).not.toHaveBeenCalled();
    expect(mocks.mutate).not.toHaveBeenCalled();
  });
});
