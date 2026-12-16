import { useEffect, useRef, useState } from 'react';
import { useNavigate } from 'react-router';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { ApiError, teamApi } from '@/lib/fetcher';
import { stageOfficeFile } from '@/open-genai/office/handoff';
import { officeAppIdForPath, officePathForFormat } from '@/open-genai/office/kinds';
import type { TalkAttachment } from './types';

type OfficePreview = {
  kind: 'sheets' | 'text' | 'slides';
  note?: string;
  text?: string;
  sheets?: { name: string; rows: string[][] }[];
  slides?: { title: string; lines: string[] }[];
};

type Kind = 'image' | 'pdf' | 'text' | 'office' | 'other' | '';

const extOf = (name: string) => name.split('.').pop()?.toLowerCase() || '';

const officeName = (name: string) => ['docx', 'xlsx', 'pptx'].includes(extOf(name));

const previewKind = (file: TalkAttachment, blob: Blob): Kind => {
  const mime = blob.type || file.mediaType || '';
  const name = file.filename.toLowerCase();
  if (mime.startsWith('image/') || /\.(png|jpe?g|gif|webp)$/.test(name)) return 'image';
  if (mime === 'application/pdf' || name.endsWith('.pdf')) return 'pdf';
  if (mime.startsWith('text/') || /\.(txt|csv|md|json|jsonl)$/.test(name)) return 'text';
  return 'other';
};

const officeOpenLabel = (name: string) => {
  const ext = extOf(name);
  if (ext === 'xlsx') return '表計算で開く';
  if (ext === 'pptx') return 'スライドで開く';
  return '文書で開く';
};

const errorText = (error: unknown, fallback: string) => {
  if (error instanceof ApiError) {
    const data = error.data as { error?: string } | undefined;
    if (data?.error) return data.error;
  }
  return fallback;
};

const saveBlob = (blob: Blob, filename: string) => {
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename || 'file';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
};

export const TalkFilePreview = ({
  roomId,
  file,
  onClose,
}: {
  roomId: string;
  file: TalkAttachment | null;
  onClose: () => void;
}) => {
  const navigate = useNavigate();
  const [url, setUrl] = useState('');
  const [text, setText] = useState('');
  const [office, setOffice] = useState<OfficePreview | null>(null);
  const [kind, setKind] = useState<Kind>('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false);
  const [opening, setOpening] = useState(false);
  const blobRef = useRef<Blob | null>(null);

  useEffect(() => {
    if (!file) return;
    let cancelled = false;
    let objectUrl = '';
    setBusy(true);
    setError('');
    setText('');
    setOffice(null);
    setKind('');
    setUrl('');
    setReady(false);
    setOpening(false);
    blobRef.current = null;
    void (async () => {
      try {
        const res = await teamApi.getBlob(
          `talk/rooms/${encodeURIComponent(roomId)}/attachments/${encodeURIComponent(file.id)}`,
        );
        if (cancelled) return;
        blobRef.current = res.blob;
        setReady(true);
        if (officeName(file.filename)) {
          const preview = await teamApi.get<OfficePreview>(
            `talk/rooms/${encodeURIComponent(roomId)}/attachments/${encodeURIComponent(file.id)}/preview`,
          );
          if (cancelled) return;
          setOffice(preview.data);
          setKind('office');
          return;
        }
        const next = previewKind(file, res.blob);
        setKind(next);
        if (next === 'text') {
          setText(await res.blob.text());
        } else if (next === 'image' || next === 'pdf') {
          objectUrl = URL.createObjectURL(res.blob);
          setUrl(objectUrl);
        }
      } catch (caught) {
        if (!cancelled) setError(errorText(caught, 'ファイルを表示できませんでした'));
      } finally {
        if (!cancelled) setBusy(false);
      }
    })();
    return () => {
      cancelled = true;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [file, roomId]);

  const download = () => {
    const blob = blobRef.current;
    if (!blob || !file) return;
    saveBlob(blob, file.filename);
  };

  const openInOffice = async () => {
    const blob = blobRef.current;
    if (!blob || !file || opening) return;
    const path = officePathForFormat(extOf(file.filename));
    if (!path) return;
    setOpening(true);
    setError('');
    try {
      const bytes = new Uint8Array(await blob.arrayBuffer());
      await stageOfficeFile(file.filename, bytes, officeAppIdForPath(path) ?? undefined);
      onClose();
      navigate(`${path}?local=1`);
    } catch (caught) {
      setError(errorText(caught, 'オフィスアプリで開けませんでした'));
      setOpening(false);
    }
  };

  const canOffice = file ? officePathForFormat(extOf(file.filename)) !== null : false;

  return (
    <CustomDialog isOpen={!!file} onClose={onClose}>
      <CustomDialogPanel className='max-w-4xl'>
        <CustomDialogHeader hasClose onClose={onClose}>
          {file?.filename || 'ファイル'}
        </CustomDialogHeader>
        <CustomDialogBody>
          <div className='flex flex-col gap-3'>
            {busy ? <p className='text-std-16N-170 text-solid-gray-700'>表示しています。</p> : null}
            {error ? (
              <p className='text-red-700' role='alert'>
                {error}
              </p>
            ) : null}
            {kind === 'pdf' && url ? (
              <iframe
                title={file?.filename || 'PDF'}
                src={url}
                className='h-[70vh] w-full rounded-8 border border-solid-gray-300 bg-white'
              />
            ) : null}
            {kind === 'image' && url ? (
              <img alt={file?.filename || ''} src={url} className='max-h-[70vh] w-full object-contain' />
            ) : null}
            {kind === 'text' ? (
              <pre className='max-h-[70vh] overflow-auto whitespace-pre-wrap rounded-8 border border-solid-gray-300 bg-white p-3 text-std-16N-170 text-solid-gray-900'>
                {text}
              </pre>
            ) : null}
            {kind === 'office' && office?.kind === 'text' ? (
              <pre className='max-h-[70vh] overflow-auto whitespace-pre-wrap rounded-8 border border-solid-gray-300 bg-white p-3 text-std-16N-170 text-solid-gray-900'>
                {office.text}
              </pre>
            ) : null}
            {kind === 'office' && office?.kind === 'sheets'
              ? office.sheets?.map((sheet) => (
                  <div key={sheet.name} className='max-h-[70vh] overflow-auto rounded-8 border border-solid-gray-300'>
                    <p className='sticky top-0 bg-solid-gray-50 px-3 py-2 text-std-16B-150 text-solid-gray-900'>
                      {sheet.name}
                    </p>
                    <table className='w-full border-collapse text-dns-14N-130'>
                      <tbody>
                        {sheet.rows.map((row, index) => (
                          <tr key={index} className='border-t border-solid-gray-200'>
                            {row.map((cell, cellIndex) => (
                              <td key={cellIndex} className='px-2 py-1 align-top text-solid-gray-900'>
                                {cell}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ))
              : null}
            {kind === 'office' && office?.kind === 'slides'
              ? office.slides?.map((slide, index) => (
                  <section key={`${slide.title}-${index}`} className='rounded-8 border border-solid-gray-300 p-3'>
                    <h3 className='text-std-16B-150 text-solid-gray-900'>{slide.title}</h3>
                    {slide.lines.map((line, lineIndex) => (
                      <p
                        key={`${index}-${lineIndex}`}
                        className='mt-1 whitespace-pre-wrap text-std-16N-170 text-solid-gray-900'
                      >
                        {line}
                      </p>
                    ))}
                  </section>
                ))
              : null}
            {kind === 'office' && office?.note ? (
              <p className='text-dns-14N-130 text-solid-gray-600'>{office.note}</p>
            ) : null}
            {kind === 'other' ? (
              <p className='text-std-16N-170 text-solid-gray-700'>
                この形式は画面では表示できません。ダウンロードして確認してください。
              </p>
            ) : null}
            <div className='flex justify-end gap-2'>
              <Button variant='outline' size='sm' type='button' onClick={onClose}>
                閉じる
              </Button>
              {canOffice ? (
                <Button
                  variant='outline'
                  size='sm'
                  type='button'
                  aria-disabled={!ready || busy || opening || undefined}
                  onClick={() => void openInOffice()}
                >
                  {opening ? '開いています...' : officeOpenLabel(file?.filename || '')}
                </Button>
              ) : null}
              <Button
                variant='solid-fill'
                size='sm'
                type='button'
                aria-disabled={!ready || busy || undefined}
                onClick={download}
              >
                ダウンロード
              </Button>
            </div>
          </div>
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};
