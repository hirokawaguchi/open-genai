import { describe, expect, it } from 'vitest';
import { mimeTypesDisagree } from '../../src/hooks/mimeAgreement';

const PPTX = 'application/vnd.openxmlformats-officedocument.presentationml.presentation';
const DOCX = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document';
const XLSX = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet';

describe('mimeTypesDisagree', () => {
  it('treats a PowerPoint zip as the same type as .pptx', () => {
    expect(mimeTypesDisagree('講演資料.pptx', PPTX, 'application/zip')).toBe(false);
  });

  it('treats Word and Excel zips the same way', () => {
    expect(mimeTypesDisagree('a.docx', DOCX, 'application/zip')).toBe(false);
    expect(mimeTypesDisagree('a.xlsx', XLSX, 'application/x-zip-compressed')).toBe(false);
    expect(mimeTypesDisagree('a.pptx', 'application/zip', PPTX)).toBe(false);
  });

  it('still rejects a different format renamed to .pptx', () => {
    expect(mimeTypesDisagree('講演資料.pptx', PPTX, 'application/pdf')).toBe(true);
    expect(mimeTypesDisagree('講演資料.pptx', PPTX, 'application/x-msdownload')).toBe(true);
  });

  it('keeps the compound-file exception for old Office files', () => {
    expect(mimeTypesDisagree('a.doc', 'application/msword', 'application/x-cfb')).toBe(false);
    expect(mimeTypesDisagree('a.xls', 'application/vnd.ms-excel', 'application/x-cfb')).toBe(false);
    expect(mimeTypesDisagree('a.ppt', 'application/vnd.ms-powerpoint', 'application/x-cfb')).toBe(
      false,
    );
  });

  it('does not flag a missing detection', () => {
    expect(mimeTypesDisagree('a.pptx', PPTX, undefined)).toBe(false);
    expect(mimeTypesDisagree('a.pdf', '', 'application/pdf')).toBe(false);
  });
});
