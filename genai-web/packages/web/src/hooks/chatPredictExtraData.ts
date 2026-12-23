import { ExtraData, UploadedFileType } from 'genai-web';
import { getS3Uri } from '@/lib/fileApi';

const stripDataUrlPrefix = (value: string | undefined): string =>
  value?.replace(/^data:(.*,)?/, '') ?? '';

const looksLikeStoredFileRef = (data: string): boolean =>
  data.startsWith('/') || data.includes('/files/') || data.startsWith('s3://');

/**
 * 推論リクエスト用に extraData を変換する。
 * 文書は保存済み URL のまま送り、質問のたびに PDF 全体を載せない。
 * 画像は従来どおり base64 で送る。
 */
export const toPredictExtraData = (
  data: ExtraData,
  uploadedFiles?: UploadedFileType[],
  base64Cache?: Record<string, string>,
): ExtraData | null => {
  if (data.type === 'video') {
    const s3Uri = getS3Uri(data.source.data ?? '');
    if (!s3Uri) return null;
    return {
      type: data.type,
      name: data.name,
      source: {
        type: 's3',
        mediaType: data.source.mediaType,
        data: s3Uri,
      },
    };
  }

  if (data.type === 'file') {
    const stored = data.source.data ?? '';
    if (stored && (data.source.type === 's3' || looksLikeStoredFileRef(stored))) {
      return {
        type: 'file',
        name: data.name,
        source: {
          type: 's3',
          mediaType: data.source.mediaType,
          data: stored,
        },
      };
    }
    const base64EncodedData =
      stripDataUrlPrefix(
        uploadedFiles?.find((uploadedFile) => uploadedFile.s3Url === data.source.data)
          ?.base64EncodedData,
      ) ||
      stripDataUrlPrefix(base64Cache?.[data.source.data]) ||
      (data.source.type === 'base64' ? stripDataUrlPrefix(stored) : '');
    if (!base64EncodedData) return null;
    return {
      type: 'file',
      name: data.name,
      source: {
        type: 'base64',
        mediaType: data.source.mediaType,
        data: base64EncodedData,
      },
    };
  }

  const base64EncodedData =
    stripDataUrlPrefix(
      uploadedFiles?.find((uploadedFile) => uploadedFile.s3Url === data.source.data)
        ?.base64EncodedData,
    ) || stripDataUrlPrefix(base64Cache?.[data.source.data]);
  if (!base64EncodedData) return null;
  return {
    type: data.type,
    name: data.name,
    source: {
      type: 'base64',
      mediaType: data.source.mediaType,
      data: base64EncodedData,
    },
  };
};
