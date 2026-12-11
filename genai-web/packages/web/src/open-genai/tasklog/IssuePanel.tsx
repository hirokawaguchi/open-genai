import { useEffect, useState, type FormEvent, type ReactNode } from 'react';
import { CustomDialog, CustomDialogPanel } from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { ExAppUsageMarkdownRenderer } from '@/features/exapp/components/ExAppUsageMarkdownRenderer';
import { DraftAssist } from './DraftAssist';
import { memberName, priorityMark, statusName, statusTone } from './present';
import type { TasklogIssue, TasklogProject, TasklogStatus } from './types';
import { Person } from './WorkViews';

type Member = { userId: string; userName: string };

type Draft = {
  title: string;
  body: string;
  status: string;
  priority: string;
  assignee: string;
  startDate: string;
  dueDate: string;
};

const emptyDraft = (statuses: TasklogStatus[], status: string | null): Draft => ({
  title: '',
  body: '',
  status: statuses.some((item) => item.key === status) ? status! : (statuses[0]?.key ?? 'open'),
  priority: 'normal',
  assignee: '',
  startDate: '',
  dueDate: '',
});

const fromIssue = (issue: TasklogIssue): Draft => ({
  title: issue.title,
  body: issue.body,
  status: issue.status,
  priority: issue.priority || 'normal',
  assignee: issue.assignee || '',
  startDate: issue.startDate || '',
  dueDate: issue.dueDate || '',
});

const Property = ({ label, children }: { label: string; children: ReactNode }) => (
  <div className='grid grid-cols-[6rem_1fr] items-center gap-2 border-b border-solid-gray-200 px-4 py-2'>
    <span className='text-dns-14N-130 text-solid-gray-600'>{label}</span>
    <div className='min-w-0 text-dns-14N-130'>{children}</div>
  </div>
);

const choiceClass =
  'h-10 w-full max-w-xs cursor-pointer rounded-8 border border-solid-gray-600 bg-white px-3 text-dns-14N-130 text-solid-gray-900';

const detailFieldClass =
  'min-h-28 w-full rounded-8 border border-solid-gray-600 bg-white px-4 py-3 text-oln-16N-100 text-solid-gray-800';

const detailPlaceholder = '背景や手順など、この課題の内容を書きます。';

/**
 * 課題の詳細。Tasklog の課題画面と同じく、件名の下に属性が並び、コメントが続く。
 */
export const IssuePanel = ({
  project,
  issue,
  members,
  canEdit,
  busy,
  initialStatus,
  currentBoxStart,
  onClose,
  onCreate,
  onPatch,
  onComment,
  onMaterialize,
}: {
  project: TasklogProject;
  issue: TasklogIssue | null;
  members: Member[];
  canEdit: boolean;
  busy: boolean;
  initialStatus: string | null;
  currentBoxStart: string | null;
  onClose: () => void;
  onCreate: (body: Record<string, unknown>) => Promise<void>;
  onPatch: (issue: TasklogIssue, body: Record<string, unknown>) => Promise<void>;
  onComment: (issue: TasklogIssue, body: string) => Promise<void>;
  onMaterialize: (issue: TasklogIssue) => Promise<void>;
}) => {
  const creating = !issue;
  const [draft, setDraft] = useState<Draft>(issue ? fromIssue(issue) : emptyDraft(project.statuses, initialStatus));
  const [editingBody, setEditingBody] = useState(creating || !issue?.body.trim());
  const [comment, setComment] = useState('');
  const [titleIdeas, setTitleIdeas] = useState<string[]>([]);

  useEffect(() => {
    setDraft(issue ? fromIssue(issue) : emptyDraft(project.statuses, initialStatus));
    setEditingBody(!issue || !issue.body.trim());
    setComment('');
    setTitleIdeas([]);
  }, [issue, project.id, project.statuses, initialStatus]);

  const patch = async (body: Record<string, unknown>) => {
    if (!issue || !canEdit) return;
    await onPatch(issue, body);
  };

  const submitCreate = async (event: FormEvent) => {
    event.preventDefault();
    await onCreate({
      projectId: project.id,
      title: draft.title,
      body: draft.body,
      status: draft.status,
      priority: draft.priority,
      assignee: draft.assignee || null,
      startDate: draft.startDate || null,
      dueDate: draft.dueDate || null,
    });
  };

  const tone = statusTone(draft.status);
  const priority = priorityMark(draft.priority || null);
  const locked = !creating && !canEdit;

  return (
    <CustomDialog isOpen onClose={onClose} frame='content'>
    <CustomDialogPanel widthClass='max-w-none' className='max-h-[calc(100dvh-var(--header-height)-2rem)] overflow-y-auto'>
    <form
      className='flex flex-col gap-4 text-solid-gray-900'
      aria-label={creating ? '課題の追加' : `${issue.issueKey} ${issue.title}`}
      onSubmit={submitCreate}
    >
      <header className='flex flex-wrap items-start justify-between gap-3'>
        <div className='min-w-0 flex-1'>
          <p className='m-0 text-dns-14B-130 text-blue-900'>{creating ? '新しい課題' : issue.issueKey}</p>
          <input
            aria-label='件名'
            className='mt-1 w-full border-0 bg-transparent text-std-20B-160 text-solid-gray-900 outline-none'
            value={draft.title}
            required
            readOnly={locked}
            onChange={(event) => setDraft({ ...draft, title: event.target.value })}
            onBlur={() => {
              if (issue && draft.title.trim() && draft.title !== issue.title) {
                void patch({ title: draft.title.trim() });
              }
            }}
          />
          {canEdit && (
            <div className='mt-2 flex flex-wrap items-center gap-2'>
              <DraftAssist
                kind='titles'
                title={draft.title}
                body={draft.body}
                label='件名の案'
                onResult={(result) => setTitleIdeas(result.titles ?? [])}
              />
              {titleIdeas.map((idea) => (
                <Button
                  key={idea}
                  type='button'
                  size='sm'
                  variant='outline'
                  onClick={() => {
                    setDraft({ ...draft, title: idea });
                    if (issue) void patch({ title: idea });
                  }}
                >
                  {idea}
                </Button>
              ))}
            </div>
          )}
        </div>
        <div className='flex flex-wrap items-end gap-3 text-dns-14N-130 text-solid-gray-700'>
          <label className='flex flex-col gap-1'>
            開始日
            <Input
              type='date'
              aria-label='開始日'
              blockSize='sm'
              className='w-44'
              disabled={locked}
              value={draft.startDate}
              onChange={(event) => {
                const startDate = event.target.value;
                setDraft({ ...draft, startDate });
                void patch({ startDate: startDate || null });
              }}
            />
          </label>
          <label className='flex flex-col gap-1'>
            期限日
            <Input
              type='date'
              aria-label='期限日'
              blockSize='sm'
              className='w-44'
              disabled={locked}
              value={draft.dueDate}
              onChange={(event) => {
                const dueDate = event.target.value;
                setDraft({ ...draft, dueDate });
                void patch({ dueDate: dueDate || null });
              }}
            />
          </label>
          <span className='inline-flex items-center gap-1 rounded-full border border-solid-gray-300 px-2 py-1' style={{ color: tone.text }}>
            <span className='size-2 rounded-full' style={{ background: tone.dot }} />
            <select
              aria-label='状態'
              className='border-0 bg-transparent outline-none'
              style={{ color: tone.text }}
              disabled={locked}
              value={draft.status}
              onChange={(event) => {
                const status = event.target.value;
                setDraft({ ...draft, status });
                void patch({ status });
              }}
            >
              {project.statuses.map((status) => (
                <option key={status.key} value={status.key}>
                  {status.name}
                </option>
              ))}
            </select>
          </span>
          <Button type='button' size='sm' variant='outline' onClick={onClose}>
            閉じる
          </Button>
        </div>
      </header>

      <div className='text-std-16N-170'>
        <div className='mb-2 flex items-center justify-between gap-2'>
          <h2 className='m-0 text-std-16B-170'>詳細</h2>
          <span className='flex flex-wrap items-center gap-2'>
            {canEdit && (
              <DraftAssist
                kind='detail'
                title={draft.title}
                body={draft.body}
                onResult={(result) => {
                  if (!result.body) return;
                  setDraft({ ...draft, body: result.body });
                  setEditingBody(true);
                }}
              />
            )}
          {!creating && canEdit && (
            <Button type='button' size='sm' variant='outline' onClick={() => setEditingBody((value) => !value)}>
              {editingBody ? '表示' : '編集'}
            </Button>
          )}
          </span>
        </div>
        {editingBody ? (
          <textarea
            aria-label='詳細'
            className={detailFieldClass}
            rows={6}
            placeholder={detailPlaceholder}
            value={draft.body}
            readOnly={locked}
            onChange={(event) => setDraft({ ...draft, body: event.target.value })}
          />
        ) : draft.body ? (
          <div className='rounded-8 border border-solid-gray-300 bg-white px-4 py-3'>
            <ExAppUsageMarkdownRenderer content={draft.body} size='sm' />
          </div>
        ) : (
          <div className={`${detailFieldClass} border-dashed text-solid-gray-420`}>{detailPlaceholder}</div>
        )}
        {!creating && editingBody && (
          <Button
            type='button'
            size='sm'
            variant='outline'
            className='mt-2'
            disabled={busy}
            onClick={() => {
              void patch({ body: draft.body });
              setEditingBody(false);
            }}
          >
            詳細を保存
          </Button>
        )}
      </div>

      <div className='grid border-t border-solid-gray-200 sm:grid-cols-2'>
        <Property label='優先度'>
          <select
            aria-label='優先度'
            className={`${choiceClass} ${priority.className}`}
            disabled={locked}
            value={draft.priority}
            onChange={(event) => {
              const next = event.target.value;
              setDraft({ ...draft, priority: next });
              void patch({ priority: next });
            }}
          >
            <option value='high'>↑ 高</option>
            <option value='normal'>→ 中</option>
            <option value='low'>↓ 低</option>
          </select>
        </Property>
        <Property label='担当者'>
          <select
            aria-label='担当者'
            className={choiceClass}
            disabled={locked}
            value={draft.assignee}
            onChange={(event) => {
              const assignee = event.target.value;
              setDraft({ ...draft, assignee });
              void patch({ assignee: assignee || null });
            }}
          >
            <option value=''>未設定</option>
            {members.map((member) => (
              <option key={member.userId} value={member.userId}>
                {member.userName}
              </option>
            ))}
          </select>
        </Property>
        <Property label='状態'>
          <span style={{ color: tone.text }}>{statusName(project.statuses, draft.status)}</span>
        </Property>
        <Property label='登録日'>{issue ? (issue.createdAt || '').slice(0, 10) || '—' : '—'}</Property>
      </div>

      {issue && (
        <section className='flex flex-col gap-2'>
          <div className='flex flex-wrap items-center justify-between gap-2'>
            <h2 className='m-0 text-std-16B-170'>今期の作業</h2>
            {canEdit && (
              <Button
                type='button'
                size='sm'
                variant='solid-fill'
                disabled={busy || (issue.works ?? []).some((work) => work.timeboxStart === currentBoxStart)}
                onClick={() => void onMaterialize(issue)}
              >
                {(issue.works ?? []).some((work) => work.timeboxStart === currentBoxStart)
                  ? '今期の作業にしてあります'
                  : '今期の作業にする'}
              </Button>
            )}
          </div>
          <ul className='m-0 flex list-none flex-col gap-1 p-0 text-dns-14N-130'>
            {(issue.works ?? []).length === 0 && (
              <li className='text-solid-gray-600'>この課題から起こした作業はまだありません。</li>
            )}
            {(issue.works ?? []).map((work) => (
              <li key={work.id}>
                {work.timeboxStart} から14日、規模 {work.size ?? '—'}
                {work.timeboxStart === currentBoxStart ? '（今期）' : ''}
              </li>
            ))}
          </ul>
        </section>
      )}

      {issue && (
        <section className='flex flex-col gap-3'>
          <h2 className='m-0 text-std-16B-170'>コメント（{issue.comments.length}）</h2>
          <ul className='m-0 flex list-none flex-col gap-2 p-0'>
            {issue.comments.map((item) => {
              const author = memberName(members, item.author) || item.author;
              return (
                <li key={item.id} className='rounded-8 border border-solid-gray-200 px-3 py-2 text-dns-14N-130'>
                  <Person name={author} />
                  <span className='ml-2 text-solid-gray-600'>{item.createdAt.slice(0, 16).replace('T', ' ')}</span>
                  <p className='m-0 mt-2 whitespace-pre-wrap'>{item.body}</p>
                </li>
              );
            })}
          </ul>
          {canEdit && (
            <div className='flex flex-col gap-2'>
              <textarea
                aria-label='コメント'
                className='min-h-16 w-full rounded-8 border border-solid-gray-300 px-3 py-2 text-dns-14N-130'
                placeholder='経過や連絡を残します。詳細の本文とは別にたまります。'
                rows={3}
                value={comment}
                onChange={(event) => setComment(event.target.value)}
              />
              <Button
                type='button'
                size='sm'
                variant='solid-fill'
                className='self-end'
                disabled={busy || !comment.trim()}
                onClick={() => {
                  const text = comment.trim();
                  if (!text) return;
                  void onComment(issue, text).then(() => setComment(''));
                }}
              >
                コメントする
              </Button>
            </div>
          )}
        </section>
      )}

      {creating && (
        <div>
          <Button type='submit' size='sm' variant='solid-fill' disabled={busy || !draft.title.trim()}>
            追加
          </Button>
        </div>
      )}
    </form>
    </CustomDialogPanel>
    </CustomDialog>
  );
};
