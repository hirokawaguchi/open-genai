const OLE_MIME: Record<string, string> = {
  '.doc': 'application/msword',
  '.xls': 'application/vnd.ms-excel',
  '.ppt': 'application/vnd.ms-powerpoint',
};

const OOXML_MIME: Record<string, string> = {
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
};

const ZIP_MIME = new Set(['application/zip', 'application/x-zip-compressed']);

const extensionOf = (name: string): string => {
  const dot = name.lastIndexOf('.');
  if (dot < 0) {
    return '';
  }
  return name.slice(dot).toLowerCase();
};

/**
 * ブラウザの拡張子判定と、先頭バイトからの判定が食い違うか。
 * Word / Excel / PowerPoint は複合ファイルや ZIP として読めるのが正常。
 */
export const mimeTypesDisagree = (
  name: string,
  browserMime: string,
  detectedMime: string | undefined,
): boolean => {
  if (!browserMime || !detectedMime || browserMime === detectedMime) {
    return false;
  }
  const ext = extensionOf(name);
  const oleMime = OLE_MIME[ext];
  if (oleMime && browserMime === oleMime && detectedMime === 'application/x-cfb') {
    return false;
  }
  const ooxmlMime = OOXML_MIME[ext];
  if (
    ooxmlMime &&
    ZIP_MIME.has(detectedMime) &&
    (browserMime === ooxmlMime || ZIP_MIME.has(browserMime))
  ) {
    return false;
  }
  if (ooxmlMime && detectedMime === ooxmlMime && ZIP_MIME.has(browserMime)) {
    return false;
  }
  return true;
};
