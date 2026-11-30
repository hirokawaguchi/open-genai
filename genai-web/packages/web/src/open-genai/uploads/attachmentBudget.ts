/** 中継の client_max_body_size（256MiB）。 */
export const PROXY_BODY_LIMIT_BYTES = 256 * 1024 * 1024;

/**
 * 添付の base64 に使える上限。リクエストのメッセージ本文が上に乗るため、
 * 中継の 256MiB より手前で止める。
 */
export const ATTACHMENT_BODY_BUDGET_BYTES = 240 * 1024 * 1024;

/** ナレッジの1ファイル上限。shared/docextract.py の MAX_DOC_BYTES 既定と同じ。 */
export const KNOWLEDGE_FILE_LIMIT_BYTES = 100 * 1024 * 1024;

export const ATTACHMENT_BODY_LIMIT_MESSAGE =
  '一度に送れる添付の合計は 256MB までです。ファイルを分けてください。';

export const KNOWLEDGE_FILE_LIMIT_MESSAGE = '1ファイルは 100MB までです。';

/** base64 にしたときのバイト数。 */
export const base64EncodedBytes = (size: number): number => {
  if (size <= 0) {
    return 0;
  }
  return Math.ceil(size / 3) * 4;
};

export const attachmentEncodedBytes = (sizes: number[]): number =>
  sizes.reduce((sum, size) => sum + base64EncodedBytes(size), 0);

export const attachmentBodyTooLarge = (sizes: number[]): boolean =>
  attachmentEncodedBytes(sizes) > ATTACHMENT_BODY_BUDGET_BYTES;
