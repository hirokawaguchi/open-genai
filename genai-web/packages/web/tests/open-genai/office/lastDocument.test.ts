import { afterEach, describe, expect, it } from 'vitest';
import {
  clearOfficeBinding,
  officeRestorePlan,
  readOfficeBinding,
  writeOfficeBinding,
} from '@/open-genai/office/lastDocument';
import { clearSavedCompose, readSavedCompose, writeSavedCompose } from '@/open-genai/procuretech-editor/composeView';

afterEach(() => {
  sessionStorage.clear();
});

describe('officeRestorePlan', () => {
  it('keeps an explicit open', () => {
    expect(officeRestorePlan({ local: '1' }, { rowId: 'r', fileId: 'f' })).toEqual({ type: 'stay' });
    expect(officeRestorePlan({ row: 'r' }, null)).toEqual({ type: 'stay' });
  });

  it('returns to the ledger row when the nav path is bare', () => {
    expect(officeRestorePlan({}, { rowId: 'row-1', fileId: 'file-1' })).toEqual({
      type: 'ledger',
      rowId: 'row-1',
      fileId: 'file-1',
    });
  });

  it('falls back to the last staged file when nothing was saved', () => {
    expect(officeRestorePlan({}, null)).toEqual({ type: 'bytes' });
  });
});

describe('office binding', () => {
  it('replaces the binding for the same app', () => {
    writeOfficeBinding('office-word', 'row-a', 'file-a');
    writeOfficeBinding('office-excel', 'row-b', 'file-b');
    writeOfficeBinding('office-word', 'row-c', 'file-c');
    expect(readOfficeBinding('office-word')).toEqual({
      appId: 'office-word',
      rowId: 'row-c',
      fileId: 'file-c',
    });
    expect(readOfficeBinding('office-excel')?.rowId).toBe('row-b');
    clearOfficeBinding('office-word');
    expect(readOfficeBinding('office-word')).toBeNull();
  });
});

describe('saved compose files', () => {
  it('restores the individual file list for the same project', () => {
    writeSavedCompose({
      projectId: 'p1',
      files: [{ name: '仕様書.docx', format: 'docx', object_key: 'obj-1' }],
      names: ['調達仕様書'],
    });
    expect(readSavedCompose('p1')?.files[0]?.name).toBe('仕様書.docx');
    expect(readSavedCompose('p2')).toBeNull();
    clearSavedCompose();
    expect(readSavedCompose('p1')).toBeNull();
  });
});
