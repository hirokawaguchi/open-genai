import { fileTypeFromBuffer, fileTypeFromStream } from 'file-type';
import { FileLimit, UploadedFileType } from 'genai-web';
import { produce } from 'immer';
import { useCallback } from 'react';
import { createWithEqualityFn as create } from 'zustand/traditional';
import * as fileApi from '@/lib/fileApi';
import { fileObjectKeyFromUrl } from '@/lib/fileUrl';
import {
  ATTACHMENT_BODY_LIMIT_MESSAGE,
  attachmentBodyTooLarge,
} from '@/open-genai/uploads/attachmentBudget';

const extractBaseURL = (url: string) => {
  return url.split(/[?#]/)[0];
};

const useFilesState = create<{
  uploadFiles: (id: string, files: File[], fileLimit: FileLimit, accept: string[]) => Promise<void>;
  checkFiles: (id: string, fileLimit: FileLimit, accept: string[]) => Promise<void>;
  uploadedFilesDict: Record<string, UploadedFileType[]>;
  errorMessagesDict: Record<string, string[]>;
  deleteUploadedFile: (
    id: string,
    fileUrl: string,
    fileLimit: FileLimit,
    accept: string[],
  ) => Promise<boolean>;
  dropPendingFile: (id: string, idx: number) => void;
  clear: (id: string) => void;
  base64Cache: Record<string, string>;
  getFileDownloadSignedUrl: (s3Url: string, cacheBase64?: boolean) => Promise<string>;
}>((set, get) => {
  const clear = (id: string) => {
    set((state) => ({
      uploadedFilesDict: produce(state.uploadedFilesDict, (draft) => {
        draft[id] = [];
      }),
      errorMessagesDict: produce(state.errorMessagesDict, (draft) => {
        draft[id] = [];
      }),
    }));
  };

  // Convert JS File Object to UploadedFileType to handle file upload status
  const convertFile2UploadedFileType = (file: File): UploadedFileType => {
    const getFileType = (fileType: string) => {
      if (fileType.includes('image')) return 'image';
      if (fileType.includes('video')) return 'video';
      return 'file';
    };
    return {
      file,
      name: file.name,
      type: getFileType(file.type),
      uploading: true,
      errorMessages: [],
    } as UploadedFileType;
  };

  // Validated given uploadedFiles, return updated uploadedFiles (no side effect) and errorMessages
  const validateUploadedFiles = async (
    uploadedFiles: UploadedFileType[],
    fileLimit: FileLimit,
    accept: string[],
  ) => {
    let fileCount = 0;
    let imageFileCount = 0;
    let videoFileCount = 0;

    // filter は非同期関数が利用できないため先に評価を行う
    const isMimeSpoofedResults = await Promise.all(
      uploadedFiles.map(async (uploadedFile) => {
        // file.type は拡張子ベースで MIME を取得する一方、fileTypeFromStream はファイルヘッダの Signature を確認する
        // Fix Safari issue: https://github.com/aws-samples/generative-ai-use-cases/pull/1001
        let realMimeType: string | undefined;
        try {
          realMimeType = (await fileTypeFromStream(uploadedFile.file.stream()))?.mime;
        } catch {
          realMimeType = (await fileTypeFromBuffer(await uploadedFile.file.arrayBuffer()))?.mime;
        }
        if (!realMimeType) {
          console.error('Failed to get file type:', uploadedFile.file.name);
          return false;
        }
        // exception when file is doc or xls
        const isDocOrXls =
          ['application/msword', 'application/vnd.ms-excel'].includes(
            uploadedFile.file.type || '',
          ) && realMimeType === 'application/x-cfb';
        const isMimeSpoofed =
          uploadedFile.file.type &&
          realMimeType &&
          uploadedFile.file.type !== realMimeType &&
          !isDocOrXls;
        return isMimeSpoofed;
      }),
    );

    // アップロードされたファイルの検証
    const updatedFiles: UploadedFileType[] = uploadedFiles.map((uploadedFile, idx) => {
      const errorMessages: string[] = [];

      // ファイルの拡張子が間違っている場合はフィルタリング
      if (isMimeSpoofedResults[idx]) {
        errorMessages.push(
          `${uploadedFile.file.name} はファイルタイプと拡張子が合致しないファイルです。`,
        );
      }

      // 許可されたファイルタイプをフィルタリング
      // 拡張子は大文字・小文字を区別せず判定する（例: 役所文書の `.PDF`）
      const mediaFormat = ('.' + uploadedFile.file.name.split('.').pop()).toLowerCase();
      const isFileTypeAllowed = accept.includes(mediaFormat);
      if (accept && accept.length === 0) {
        errorMessages.push(`このモデルはファイルに対応していません。`);
      } else if (!isFileTypeAllowed) {
        errorMessages.push(
          `${uploadedFile.file.name} は許可されていない拡張子です。利用できる拡張子は ${accept.join(', ')} です`,
        );
      }

      // ファイルサイズによるフィルタリング
      const getMaxFileSizeMB = (fileType: string) => {
        if (fileType.includes('image')) return fileLimit.maxImageFileSizeMB;
        if (fileType.includes('video')) return fileLimit.maxVideoFileSizeMB;
        return fileLimit.maxFileSizeMB;
      };
      const maxSizeMB = getMaxFileSizeMB(uploadedFile.file.type) || 0;
      const isFileSizeAllowed = uploadedFile.file.size <= maxSizeMB * 1e6;
      if (!isFileSizeAllowed) {
        errorMessages.push(
          `${uploadedFile.file.name} は最大ファイルサイズ ${maxSizeMB} MB を超えています。`,
        );
      }

      // ファイル数によるフィルタリング
      let isFileNumberAllowed = false;
      if (uploadedFile.file.type.includes('image')) {
        imageFileCount += 1;
        isFileNumberAllowed = imageFileCount <= (fileLimit.maxImageFileCount || 0);
        if (!isFileNumberAllowed) {
          errorMessages.push(`画像ファイルは ${fileLimit.maxImageFileCount} 個以下にしてください`);
        }
      } else if (uploadedFile.file.type.includes('video')) {
        videoFileCount += 1;
        isFileNumberAllowed = videoFileCount <= (fileLimit.maxVideoFileCount || 0);
        if (!isFileNumberAllowed) {
          errorMessages.push(`動画ファイルは ${fileLimit.maxVideoFileCount} 個以下にしてください`);
        }
      } else {
        fileCount += 1;
        isFileNumberAllowed = fileCount <= (fileLimit.maxFileCount || 0);
        if (!isFileNumberAllowed) {
          errorMessages.push(`ファイルは ${fileLimit.maxFileCount} 個以下にしてください`);
        }
      }

      return {
        ...uploadedFile,
        errorMessages: errorMessages,
      } as UploadedFileType;
    });

    const errorMessages = [
      ...new Set(updatedFiles.flatMap((uploadedFile) => uploadedFile.errorMessages)),
    ];
    if (attachmentBodyTooLarge(updatedFiles.map((uploadedFile) => uploadedFile.file.size))) {
      errorMessages.push(ATTACHMENT_BODY_LIMIT_MESSAGE);
    }

    return {
      uploadedFiles: updatedFiles,
      errorMessages,
    };
  };

  // Refresh error messages
  const checkFiles = async (id: string, fileLimit: FileLimit, accept: string[]) => {
    // Get current files
    const currentUploadedFiles = get().uploadedFilesDict[id] ?? [];

    // Get updated error messages
    const { uploadedFiles: newUploadedFiles, errorMessages } = await validateUploadedFiles(
      currentUploadedFiles,
      fileLimit,
      accept,
    );

    set(
      produce((state) => {
        state.uploadedFilesDict[id] = newUploadedFiles;
        state.errorMessagesDict[id] = errorMessages;
      }),
    );
  };

  // Handle File Uploads
  const uploadFiles = async (id: string, files: File[], fileLimit: FileLimit, accept: string[]) => {
    // Get File
    const currentUploadedFiles = get().uploadedFilesDict[id] ?? [];
    const newUploadedFiles: UploadedFileType[] = [
      ...currentUploadedFiles,
      ...files.map(convertFile2UploadedFileType),
    ];

    // Validate File
    const { uploadedFiles: validatedFiles, errorMessages } = await validateUploadedFiles(
      newUploadedFiles,
      fileLimit,
      accept,
    );

    // 拡張子やサイズで落ちたファイルはサーバへ置かない。
    // 個人情報チェックまで進むと、送れる添付に見えてしまう。
    const queuedFiles = validatedFiles.map((uploadedFile) =>
      uploadedFile.errorMessages.length > 0 ? { ...uploadedFile, uploading: false } : uploadedFile,
    );

    set(
      produce((state) => {
        state.uploadedFilesDict[id] = queuedFiles;
        state.errorMessagesDict[id] = errorMessages;
      }),
    );
    // Upload File
    get().uploadedFilesDict[id].forEach((uploadedFile, idx) => {
      if (!uploadedFile.uploading || uploadedFile.errorMessages.length > 0) return;

      // 「画像アップロード => 署名付きURL取得 => 画像ダウンロード」だと、画像が画面に表示されるまでに時間がかかるため、
      // 選択した画像をローカルでBASE64エンコーディングし、そのまま画面に表示する（UX改善のため）
      const reader = new FileReader();
      reader.readAsDataURL(uploadedFile.file);
      reader.onload = () => {
        set(
          produce((state) => {
            state.uploadedFilesDict[id][idx].base64EncodedData = reader.result?.toString();
          }),
        );
      };

      const mediaFormat = uploadedFile.file.name.split('.').pop() as string;
      const uploadFailedMessage =
        'アップロードに失敗しました。ファイルを外して、もう一度添付してください。';

      const sameFile = (file: UploadedFileType | undefined) =>
        !!file && file.file === uploadedFile.file;

      // 署名付き URL の取得（並列実行させるために、await せずに実行）
      // 失敗しても uploading を戻さないと、送信ボタンが無反応のままになる
      fileApi
        .getSignedUrl({
          filename: uploadedFile.file.name,
          mediaFormat: mediaFormat,
        })
        .then(async (signedUrlRes) => {
          const signedUrl = signedUrlRes.data;
          const fileUrl = extractBaseURL(signedUrl); // 署名付き url からクエリパラメータを除外
          // ファイルのアップロード（応答に個人情報警告が付く場合がある）。
          // 保存と正規表現検知までで返る。氏名判定(GiNZA)は pii_pending のとき後から届く。
          const scan = await fileApi.uploadFile(signedUrl, { file: uploadedFile.file });
          set(
            produce((state) => {
              const file = state.uploadedFilesDict[id]?.[idx];
              if (!sameFile(file)) return;
              file.uploading = false;
              file.s3Url = fileUrl;
              file.piiWarned = Boolean(scan?.warned);
              file.piiCategories = scan?.categories ?? [];
              file.piiHits = scan?.hits ?? [];
              file.piiMessage = scan?.message;
              state.base64Cache = {
                ...state.base64Cache,
                [fileUrl]: reader.result?.toString() ?? '',
              };
            }),
          );

          // 氏名判定は背後で走る。結果が出たら警告表示へ足す（添付操作は待たせない）。
          if (scan?.pii_pending && scan?.pii_poll_url) {
            const ner = await fileApi.pollUploadPii(scan.pii_poll_url);
            if (ner && ner.ready) {
              set(
                produce((state) => {
                  const file = state.uploadedFilesDict[id]?.[idx];
                  if (!sameFile(file)) return;
                  file.piiWarned = Boolean(ner.warned);
                  file.piiCategories = ner.categories ?? [];
                  file.piiHits = ner.hits ?? [];
                  file.piiMessage = ner.message;
                }),
              );
            }
          }
        })
        .catch(() => {
          set(
            produce((state) => {
              const files = state.uploadedFilesDict[id];
              const file = files?.[idx];
              if (!files || !sameFile(file)) return;
              file.uploading = false;
              if (!file.errorMessages.includes(uploadFailedMessage)) {
                file.errorMessages.push(uploadFailedMessage);
              }
              state.errorMessagesDict[id] = [
                ...new Set(files.flatMap((item: UploadedFileType) => item.errorMessages)),
              ];
            }),
          );
        });
    });
  };

  // 署名 URL を得る前に失敗した添付はサーバに無いので、一覧から外すだけ
  const dropPendingFile = (id: string, idx: number) => {
    set(
      produce((state) => {
        const files = state.uploadedFilesDict[id];
        const file = files?.[idx];
        if (!files || !file || file.s3Url) return;
        files.splice(idx, 1);
        state.errorMessagesDict[id] = [
          ...new Set(files.flatMap((item: UploadedFileType) => item.errorMessages)),
        ];
      }),
    );
  };

  // Delete Uploaded File
  const deleteUploadedFile = async (
    id: string,
    fileUrl: string,
    fileLimit: FileLimit,
    accept: string[],
  ) => {
    const baseUrl = extractBaseURL(fileUrl);
    const findTargetIndex = () =>
      get().uploadedFilesDict[id].findIndex((file) => file.s3Url === baseUrl);

    let targetIndex = findTargetIndex();
    if (targetIndex > -1) {
      const s3Url = get().uploadedFilesDict[id][targetIndex].s3Url ?? '';
      const fileName = fileObjectKeyFromUrl(s3Url);

      if (fileName) {
        // Set deleting state
        set(
          produce((state) => {
            state.uploadedFilesDict[id][targetIndex].deleting = true;
          }),
        );

        try {
          await fileApi.deleteUploadedFile(fileName);
        } catch (error) {
          // サーバ削除に失敗しても UI 上は外す（再クリックでログアウト等に繋がらないようにする）
          console.error('Failed to delete uploaded file:', error);
        }

        // 削除処理中に他の画像も削除された場合に、Indexがズレるため再取得する
        targetIndex = findTargetIndex();
        if (targetIndex > -1) {
          set(
            produce((state) => {
              state.uploadedFilesDict[id].splice(targetIndex, 1);
            }),
          );
        }

        // Refresh error messages
        await checkFiles(id, fileLimit, accept);

        return true;
      }
    }
    return false;
  };

  // getFileDownloadSignedUrl に Base64 キャッシュ機能を追加
  const getFileDownloadSignedUrl = async (s3Url: string, cacheBase64?: boolean) => {
    const url = await fileApi.getFileDownloadSignedUrl(s3Url);

    // Base64 キャッシュが要求された場合
    if (cacheBase64) {
      try {
        const response = await fetch(url);
        const blob = await response.blob();
        const reader = new FileReader();

        const base64Data = await new Promise<string>((resolve) => {
          reader.onloadend = () => resolve(reader.result as string);
          reader.readAsDataURL(blob);
        });

        // キャッシュを更新
        set((state) => ({
          base64Cache: {
            ...state.base64Cache,
            [s3Url]: base64Data,
          },
        }));
      } catch (error) {
        console.error('Failed to cache base64 data:', error);
      }
    }

    return url;
  };

  return {
    clear,
    uploadedFilesDict: {},
    errorMessagesDict: {},
    uploadFiles,
    checkFiles,
    deleteUploadedFile,
    dropPendingFile,
    base64Cache: {},
    getFileDownloadSignedUrl,
  };
});

export const useFiles = (id: string) => {
  const {
    uploadFiles,
    checkFiles,
    clear,
    uploadedFilesDict,
    deleteUploadedFile,
    dropPendingFile,
    errorMessagesDict,
    base64Cache,
    getFileDownloadSignedUrl,
  } = useFilesState();

  return {
    uploadFiles: (files: File[], fileLimit: FileLimit, accept: string[]) =>
      uploadFiles(id, files, fileLimit, accept),
    checkFiles: useCallback(
      (fileLimit: FileLimit, accept: string[]) => checkFiles(id, fileLimit, accept),
      [checkFiles, id],
    ),
    errorMessages: errorMessagesDict[id] ?? [],
    clear: () => clear(id),
    uploadedFiles: uploadedFilesDict[id] ?? [],
    deleteUploadedFile: (fileUrl: string, fileLimit: FileLimit, accept: string[]) =>
      deleteUploadedFile(id, fileUrl, fileLimit, accept),
    dropPendingFile: (idx: number) => dropPendingFile(id, idx),
    uploading: uploadedFilesDict[id]?.some((uploadedFile) => uploadedFile.uploading) ?? false,
    base64Cache,
    getFileDownloadSignedUrl,
  };
};
