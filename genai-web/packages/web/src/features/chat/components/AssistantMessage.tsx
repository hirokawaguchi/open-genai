import type { ShownMessage } from 'genai-web';
import { useEffect, useRef, useState } from 'react';
import { Markdown } from '@/components/Markdown';
import { latexToPlain } from '@/components/latexToPlain';
import { ButtonCopy } from '@/components/ui/ButtonCopy';
import { Button } from '@/components/ui/dads/Button';
import { ProgressIndicator } from '@/components/ui/dads/ProgressIndicator';
import { ReplayIcon } from '@/components/ui/icons/ReplayIcon';
import { DiagramSupplement } from '@/features/chat/components/DiagramSupplement';
import { ExportAnswerPowerPoint } from '@/features/chat/components/ExportAnswerPowerPoint';
import { ExportAnswerWord } from '@/features/chat/components/ExportAnswerWord';
import { ImageSupplement } from '@/features/chat/components/ImageSupplement';
import { FileCard } from '@/features/chat/components/FileCard';
import { ZoomUpImage } from '@/features/chat/components/ZoomUpImage';
import { ZoomUpVideo } from '@/features/chat/components/ZoomUpVideo';
import { useFiles } from '@/hooks/useFiles';
import { NotebookSourceHandoff } from '@/open-genai/notebook/NotebookSourceHandoff';
import { useUsecasePath } from '@/hooks/useUsecasePath';
import { useTyping } from '@/hooks/useTyping';

type Props = {
  idx?: number;
  chatContent: ShownMessage;
  chatId?: string;
  loading?: boolean;
  allowRetry?: boolean;
  retryGeneration?: () => void;
  onOpenLink?: (url: string) => void;
};

export const AssistantMessage = ({
  idx,
  chatContent,
  chatId,
  loading,
  allowRetry,
  retryGeneration,
  onOpenLink,
}: Props) => {
  const { usecase } = useUsecasePath();
  const { getFileDownloadSignedUrl } = useFiles(usecase);
  const copyTextRef = useRef<HTMLDivElement>(null);

  const { typingTextOutput } = useTyping(loading, chatContent.content);
  const answerText = latexToPlain(chatContent.content || '');

  const [signedUrls, setSignedUrls] = useState<string[]>([]);

  useEffect(() => {
    if (chatContent.extraData) {
      setSignedUrls(new Array(chatContent.extraData.length).fill(undefined));
      Promise.all(
        chatContent.extraData.map(async (file) => {
          if (file.source.type === 's3') {
            return await getFileDownloadSignedUrl(file.source.data, true);
          } else {
            return file.source.data;
          }
        }),
      ).then((results) => setSignedUrls(results));
    } else {
      setSignedUrls([]);
    }
  }, [chatContent.extraData, getFileDownloadSignedUrl]);

  return (
    <article className='border border-solid-gray-420 bg-white p-4 rounded-12 lg:px-6'>
      <div className='flex w-full max-w-[calc(1024/16*1rem)] flex-col justify-between'>
        <div className='flex w-full gap-4'>
          <h2 className='sr-only'>AIの回答</h2>

          <div className='mt-1 w-full'>
            {chatContent.trace && (
              <details className='mb-2 cursor-pointer rounded-sm border p-2'>
                <summary className='text-sm'>
                  <div className='inline-flex gap-1'>
                    トレース
                    {loading && !chatContent.content && (
                      <div className='size-5 animate-spin rounded-full border-4 border-blue-500 border-t-transparent' />
                    )}
                  </div>
                </summary>
                <Markdown prefix={`${idx}-trace`} onOpenLink={onOpenLink}>
                  {chatContent.trace}
                </Markdown>
              </details>
            )}
            {chatContent.extraData && (
              <div className='-mt-1 mb-2 flex flex-wrap gap-2 empty:mt-0! empty:mb-0!'>
                {chatContent.extraData.map((data, dataIdx) => {
                  if (data.type === 'image') {
                    return (
                      <ZoomUpImage
                        key={`${chatContent.id}-${data.type}-${dataIdx}`}
                        src={signedUrls[dataIdx]}
                        size='md'
                        loading={!signedUrls[dataIdx]}
                        filename={data.name}
                        alt={`アップロードした画像: ${data.name}`}
                      />
                    );
                  } else if (data.type === 'file') {
                    return (
                      <FileCard
                        key={`${chatContent.id}-${data.type}-${dataIdx}`}
                        filename={data.name}
                        filetype={data.name.split('.').pop() as string}
                        url={signedUrls[dataIdx]}
                        loading={!signedUrls[dataIdx]}
                        size='md'
                      />
                    );
                  } else if (data.type === 'video') {
                    return (
                      <ZoomUpVideo
                        key={`${chatContent.id}-${data.type}-${dataIdx}`}
                        filename={data.name}
                        src={signedUrls[dataIdx]}
                        size='md'
                      />
                    );
                  }
                })}
              </div>
            )}
            <div ref={copyTextRef}>
              <Markdown prefix={`${idx}`} onOpenLink={onOpenLink}>
                {typingTextOutput}
              </Markdown>
            </div>
            {loading && <ProgressIndicator className='my-0.5' />}

            <div className='mt-2 text-right text-std-16N-175 text-solid-gray-536 lg:mb-0'>
              {chatContent.llmType}
            </div>
          </div>
        </div>

        <div className='mt-1 flex flex-wrap items-center justify-end gap-x-1 gap-y-1 print:hidden [&_button]:shrink-0 [&_button]:whitespace-nowrap'>
          {!loading && (
            <>
              {usecase === '/chat' &&
                chatId &&
                chatContent.messageId &&
                chatContent.createdDate &&
                chatContent.content?.trim() && (
                  <>
                    <DiagramSupplement
                      chatId={chatId}
                      messageId={chatContent.messageId}
                      content={chatContent.content}
                      modelId={chatContent.llmType}
                    />
                    <ImageSupplement
                      chatId={chatId}
                      messageId={chatContent.messageId}
                      content={chatContent.content}
                      modelId={chatContent.llmType}
                    />
                  </>
                )}
              {allowRetry && (
                <Button
                  variant='text'
                  size='sm'
                  className='inline-flex justify-center items-center gap-x-1'
                  onClick={() => retryGeneration?.()}
                >
                  <ReplayIcon className='shrink-0' aria-hidden={true} />
                  再生成
                </Button>
              )}
              <ButtonCopy className='mr-0.5' text={answerText} targetRef={copyTextRef} />
              <NotebookSourceHandoff
                text={answerText}
                filename='チャット.md'
                titlePrefix='チャット'
                appearance='text'
                label='ノート'
              />
              <ExportAnswerWord text={answerText} targetRef={copyTextRef} />
              <ExportAnswerPowerPoint text={answerText} modelId={chatContent.llmType} />
            </>
          )}
        </div>
      </div>
    </article>
  );
};
