import { Button } from '@/components/ui/dads/Button';
import type { TasklogDraft } from './useTasklog';
import { useTasklogDraft } from './useTasklog';

/**
 * 空欄の横に置く「案を出す」。結果は欄へ入れるだけで、保存は呼び出し側が行う。
 */
export const DraftAssist = ({
  kind,
  title = '',
  hint = '',
  body = '',
  label = '案を出す',
  onResult,
}: {
  kind: 'completion' | 'detail' | 'titles' | 'wiki';
  title?: string;
  hint?: string;
  body?: string;
  label?: string;
  onResult: (draft: TasklogDraft) => void;
}) => {
  const assist = useTasklogDraft();
  const ready = Boolean(title.trim() || hint.trim() || body.trim());
  return (
    <span className='inline-flex flex-col items-start gap-1'>
      <Button
        type='button'
        size='sm'
        variant='outline'
        disabled={assist.busy || !ready}
        onClick={() => {
          void (async () => {
            const result = await assist.draft(kind, { title, hint, body });
            if (result) onResult(result);
          })();
        }}
      >
        {assist.busy ? '案を出しています' : label}
      </Button>
      {assist.error && (
        <span className='text-dns-14N-130 text-red-800' role='alert'>
          {assist.error}
        </span>
      )}
    </span>
  );
};
