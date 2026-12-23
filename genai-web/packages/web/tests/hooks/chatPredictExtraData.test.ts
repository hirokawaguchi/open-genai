import { describe, expect, it } from 'vitest';
import { toPredictExtraData } from '@/hooks/chatPredictExtraData';

describe('toPredictExtraData', () => {
  it('sends stored document URLs without embedding the file body', () => {
    const converted = toPredictExtraData(
      {
        type: 'file',
        name: 'plan.pdf',
        source: {
          type: 's3',
          mediaType: 'application/pdf',
          data: '/api/files/11111111-1111-1111-1111-111111111111/plan.pdf',
        },
      },
      [
        {
          file: new File(['dummy'], 'plan.pdf', { type: 'application/pdf' }),
          name: 'plan.pdf',
          type: 'file',
          uploading: false,
          errorMessages: [],
          s3Url: '/api/files/11111111-1111-1111-1111-111111111111/plan.pdf',
          base64EncodedData: 'data:application/pdf;base64,AAAA',
        },
      ],
      {
        '/api/files/11111111-1111-1111-1111-111111111111/plan.pdf':
          'data:application/pdf;base64,AAAA',
      },
    );

    expect(converted).toEqual({
      type: 'file',
      name: 'plan.pdf',
      source: {
        type: 's3',
        mediaType: 'application/pdf',
        data: '/api/files/11111111-1111-1111-1111-111111111111/plan.pdf',
      },
    });
  });

  it('still sends images as base64', () => {
    const converted = toPredictExtraData(
      {
        type: 'image',
        name: 'photo.png',
        source: {
          type: 's3',
          mediaType: 'image/png',
          data: '/api/files/img/photo.png',
        },
      },
      undefined,
      { '/api/files/img/photo.png': 'data:image/png;base64,QUJD' },
    );

    expect(converted?.source).toEqual({
      type: 'base64',
      mediaType: 'image/png',
      data: 'QUJD',
    });
  });
});
