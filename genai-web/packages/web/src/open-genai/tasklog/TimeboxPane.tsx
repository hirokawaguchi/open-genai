import { useState, type DragEvent, type FormEvent } from 'react';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { Label } from '@/components/ui/dads/Label';
import type {
  NishukanCompletedWork,
  NishukanHome,
  NishukanIssue,
  NishukanTemplate,
} from '@/open-genai/nishukan/types';
import { DraftAssist } from './DraftAssist';
import type { TasklogMember } from './types';
import type { useTasklogActions } from './useTasklog';

type Actions = ReturnType<typeof useTasklogActions>;
type BoxFocus = 'previous' | 'current' | 'next';

const STATUS: { id: string; label: string }[] = [
  { id: 'todo', label: '未着手' },
  { id: 'doing', label: '対応中' },
  { id: 'waiting', label: '待ち' },
  { id: 'done', label: '完了' },
];

const fieldClass =
  'h-10 w-full rounded-6 border border-solid border-solid-gray-600 bg-white px-3 text-std-16N-170';
const SIZE_OPTIONS = ['0.25', '0.5', '1', '2', '3', '5', '8'];

const formatSize = (value: number) => {
  const quarters = Math.round(value * 4) / 4;
  return Number.isInteger(quarters) ? String(quarters) : String(quarters);
};

const formatValue = (value: number) => String(Math.round(value * 100) / 100);

const sizeHistoryText = (detail: string) => {
  const [from, to] = detail.split('→');
  if (!from) return `規模を ${to} にした`;
  return `規模を ${from} から ${to} に変えた`;
};

const historyWhen = (iso: string) => {
  const date = new Date(iso.endsWith('Z') ? iso : `${iso}Z`);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
};

const bigrams = (text: string) => {
  const chars = [...text.replace(/\s+/g, '')];
  const found = new Set<string>();
  for (let index = 0; index < chars.length - 1; index += 1) found.add(chars[index] + chars[index + 1]);
  return found;
};

/** 完了済みの作業のうち、件名が最も近いものの規模。 */
const suggestSize = (title: string, past: NishukanCompletedWork[]) => {
  const query = title.trim();
  if ([...query.replace(/\s+/g, '')].length < 2) return null;
  const left = bigrams(query);
  if (left.size === 0) return null;
  let best: (NishukanCompletedWork & { score: number }) | null = null;
  for (const item of past) {
    if (item.title.trim() === query) return { ...item, score: 1 };
    const right = bigrams(item.title);
    if (right.size === 0) continue;
    let shared = 0;
    for (const gram of left) if (right.has(gram)) shared += 1;
    const score = shared / new Set([...left, ...right]).size;
    if (!best || score > best.score) best = { ...item, score };
  }
  if (!best || best.score < 0.34) return null;
  return best;
};

/**
 * 規模 1 を文が収まる高さにし、規模が2倍になるごとに一段だけ高くする。
 * 直線で伸ばすと、人数分の休暇が縦長になる。
 */
const cardMinHeight = (size: number | null) => {
  const amount = Math.min(Math.max(size ?? 1, 0.25), 8);
  const rem = Math.max(3.5, 4.5 + 1.1 * Math.log2(amount));
  return `${rem.toFixed(2)}rem`;
};

const statusLabel = (id: string) => STATUS.find((item) => item.id === id)?.label ?? id;

const projectLabel = (issue: NishukanIssue) => {
  if (!issue.sourceIssueKey) return '';
  return issue.sourceProjectName
    ? `${issue.sourceProjectName} ${issue.sourceIssueKey}`
    : issue.sourceIssueKey;
};

export const TimeboxPane = ({
  home,
  members,
  actions,
  onRefresh,
}: {
  home: NishukanHome;
  members: TasklogMember[];
  actions: Actions;
  onRefresh: () => Promise<void>;
}) => {
  const [focus, setFocus] = useState<BoxFocus>('current');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [receipt, setReceipt] = useState<string | null>(null);
  const [draggingId, setDraggingId] = useState<string | null>(null);
  const [dropColumn, setDropColumn] = useState<string | null>(null);
  const [setup, setSetup] = useState(false);
  const [adding, setAdding] = useState(false);

  const focusBox = home.boxes?.[focus];
  const focusStart = focusBox?.start ?? '';
  const planInBox = (home.planIssues ?? []).filter((issue) => issue.timeboxStart === focusStart);
  const undecided = (home.planIssues ?? []).filter((issue) => !issue.timeboxStart);
  const leaveInBox = (home.leaveIssues ?? []).filter((issue) => issue.timeboxStart === focusStart);
  const holidays = leaveInBox.filter((issue) => issue.holidayDate);
  const vacations = leaveInBox.filter((issue) => !issue.holidayDate);
  const routineInBox = (home.routine ?? [])
    .map((group) => {
      const issues = group.issues.filter((issue) => issue.timeboxStart === focusStart);
      return { ...group, issues, count: issues.length };
    })
    .filter((group) => group.count > 0);
  const columns =
    focus === 'previous' ? STATUS : [{ id: 'unscheduled', label: 'いつかやること' }, ...STATUS];
  const allWork = [
    ...(home.planIssues ?? []),
    ...(home.leaveIssues ?? []),
    ...(home.routine ?? []).flatMap((group) => group.issues),
  ];
  const selected = allWork.find((issue) => issue.id === selectedId) ?? null;
  const sizeOf = (issues: NishukanIssue[]) =>
    issues.reduce((sum, issue) => sum + (issue.size ?? 0), 0);

  const move = async (issue: NishukanIssue, columnId: string) => {
    setNotice(null);
    if (!issue.timeboxStart) {
      if (columnId !== 'todo') {
        setNotice('いつかやることから移せるのは、見ている期の未着手です。');
        return;
      }
      const updated = await actions.updateIssue(issue.id, {
        status: 'todo',
        timeboxStart: focusStart,
      });
      if (updated) await onRefresh();
      return;
    }
    if (columnId === 'unscheduled') {
      if (issue.kind === 'leave' || issue.status !== 'todo' || issue.timeboxStart !== focusStart) {
        setNotice('いつかやることに戻せるのは、見ている期の未着手です。');
        return;
      }
      const updated = await actions.updateIssue(issue.id, { timeboxStart: null });
      if (updated) await onRefresh();
      return;
    }
    if (columnId === 'done') return;
    const updated = await actions.updateIssue(issue.id, { status: columnId });
    if (updated) await onRefresh();
  };

  const teamName = home.teams?.find((team) => team.teamId === home.teamId)?.teamName ?? '';
  return (
    <div className='flex flex-col gap-3 p-4'>
      {teamName && <h2 className='m-0 text-std-18B-160 text-solid-gray-900'>{teamName}</h2>}
      <div className='flex flex-wrap items-center justify-between gap-2'>
        <div className='flex flex-wrap gap-2' role='tablist' aria-label='スプリント'>
          {(
            [
              ['previous', '前期'],
              ['current', '今期'],
              ['next', '次期'],
            ] as const
          ).map(([id, label]) => {
            const box = home.boxes?.[id];
            return (
              <button
                key={id}
                type='button'
                role='tab'
                aria-selected={focus === id}
                className={
                  focus === id
                    ? 'rounded-6 border border-blue-900 bg-blue-50 px-3 py-1.5 text-std-16B-170 text-blue-900'
                    : 'rounded-6 border border-solid-gray-420 bg-white px-3 py-1.5 text-std-16N-170'
                }
                onClick={() => setFocus(id)}
              >
                {label}
                {box ? ` ${box.start} 〜 ${box.end}` : ''}
              </button>
            );
          })}
        </div>
        <div className='flex flex-wrap gap-2'>
          <Button variant='solid-fill' size='sm' onClick={() => setAdding(true)}>
            作業・休暇の追加
          </Button>
          <Button variant='outline' size='sm' onClick={() => setSetup(true)}>
            チームの設定
          </Button>
        </div>
      </div>
      <p className='m-0 text-dns-16N-130 text-solid-gray-700'>
        作業 {formatSize(sizeOf(planInBox))}、定型作業{' '}
        {formatSize(routineInBox.reduce((sum, group) => sum + group.size, 0))}、休暇{' '}
        {formatSize(sizeOf(leaveInBox))}。箱の規模は {formatSize(focusBox?.size ?? 0)} です。
      </p>
      <p className='m-0 text-dns-16N-130 text-solid-gray-800'>
        {focusBox?.baseline ? (
          <>
            チームバリュー {formatValue(focusBox.teamValue ?? 0)}（完了{' '}
            {formatSize(focusBox.doneSize ?? 0)}人日 / 基準 {formatSize(focusBox.baseline)}人日 =
            平日{focusBox.weekdays}日 × {home.headcount}人）
          </>
        ) : (
          <>チームバリューは、チームの人数を設定すると出ます。基準は平日の日数 × 人数です。</>
        )}
      </p>
      {(notice || actions.error) && (
        <p className='m-0 text-dns-16N-130 text-red-800' role='alert'>
          {notice || actions.error}
        </p>
      )}
      {receipt && (
        <p className='m-0 text-dns-16N-130 text-solid-gray-800'>
          受付鍵を発行しました。この場で控えてください。{receipt}
        </p>
      )}

      {setup && home.teamId && (
        <TeamSetup
          home={home}
          members={members}
          actions={actions}
          receipt={receipt}
          onClose={() => setSetup(false)}
          onRefresh={onRefresh}
          onReceipt={setReceipt}
        />
      )}
      <div className='flex gap-2 overflow-x-auto'>
            {columns.map((column) => {
              const plans =
                column.id === 'unscheduled'
                  ? undecided
                  : planInBox.filter((issue) => issue.status === column.id);
              const routines =
                column.id === 'unscheduled'
                  ? (home.routine ?? []).flatMap((group) =>
                      group.issues.filter((issue) => !issue.timeboxStart),
                    )
                  : routineInBox.flatMap((group) =>
                      group.issues.filter((issue) => issue.status === column.id),
                    );
              const vacationHere =
                column.id === 'unscheduled' ? [] : vacations.filter((issue) => issue.status === column.id);
              const calendarHere =
                column.id === 'done'
                  ? [...holidays].sort((left, right) =>
                      (left.holidayDate || '').localeCompare(right.holidayDate || ''),
                    )
                  : [];
              const cards = [...plans, ...routines, ...vacationHere, ...calendarHere];
              return (
                <section
                  key={column.id}
                  className={`flex w-56 shrink-0 flex-col gap-2 rounded-8 p-2 ${dropColumn === column.id ? 'bg-blue-50 outline outline-2 outline-blue-900' : 'bg-solid-gray-50'}`}
                  onDragOver={(event) => {
                    if (!draggingId || column.id === 'done') return;
                    const dragging = allWork.find((item) => item.id === draggingId);
                    if (
                      column.id === 'unscheduled' &&
                      (!dragging ||
                        dragging.kind === 'leave' ||
                        dragging.status !== 'todo' ||
                        dragging.timeboxStart !== focusStart)
                    ) {
                      return;
                    }
                    event.preventDefault();
                    setDropColumn(column.id);
                  }}
                  onDrop={(event: DragEvent) => {
                    event.preventDefault();
                    setDropColumn(null);
                    const issue = allWork.find((item) => item.id === draggingId);
                    setDraggingId(null);
                    if (issue) void move(issue, column.id);
                  }}
                >
                  <h2 className='m-0 text-std-16B-170'>
                    {column.label}
                    <span className='ml-1 text-dns-14N-130 text-solid-gray-600'>
                      {cards.length}
                    </span>
                  </h2>
                  <ul className='m-0 flex list-none flex-col gap-2 p-0'>
                    {cards.map((issue) => (
                      <li key={issue.id}>
                        <button
                          type='button'
                          draggable={issue.kind !== 'leave' && issue.status !== 'done'}
                          onDragStart={() => setDraggingId(issue.id)}
                          onClick={() => setSelectedId(issue.id)}
                          style={{ minHeight: cardMinHeight(issue.size) }}
                          className='flex w-full cursor-pointer flex-col justify-start rounded-8 border border-solid-gray-420 bg-white p-2 text-left hover:border-blue-900'
                        >
                          {issue.holidayDate && (
                            <span className='block text-dns-14N-130 text-solid-gray-600'>
                              {issue.holidayDate}
                            </span>
                          )}
                          {projectLabel(issue) && (
                            <span className='block text-dns-14B-130 text-blue-900'>
                              {projectLabel(issue)}
                            </span>
                          )}
                          <span className='block text-std-16N-170 text-blue-900'>{issue.title}</span>
                          <span className='block text-dns-14N-130 text-solid-gray-600'>
                            {issue.kind === 'leave' ? '休暇' : issue.templateName || '作業'} · 規模{' '}
                            {formatSize(issue.size ?? 0)}
                            {issue.timeboxStart ? ` · ${statusLabel(issue.status)}` : ''}
                          </span>
                        </button>
                      </li>
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>

          {selected && (
            <WorkPanel
              issue={selected}
              isChief={Boolean(home.isChief)}
              canEditSize={
                selected.kind !== 'leave'
                  ? Boolean(home.isMember || home.isAdmin || home.isChief)
                  : Boolean(home.isAdmin || home.isChief)
              }
              busy={actions.busy}
              onClose={() => setSelectedId(null)}
              onSize={async (size) => {
                const updated = await actions.updateIssue(selected.id, { size });
                if (updated) await onRefresh();
              }}
              onStatus={async (status) => {
                const updated = await actions.updateIssue(selected.id, { status });
                if (updated) await onRefresh();
              }}
              onCheck={async (checkId, done) => {
                const updated = await actions.setCheck(selected.id, checkId, done);
                if (updated) await onRefresh();
              }}
              onComplete={async () => {
                const updated = await actions.updateIssue(selected.id, { complete: true });
                if (updated) await onRefresh();
              }}
              onComment={async (body) => {
                const updated = await actions.comment(selected.id, body);
                if (updated) await onRefresh();
              }}
            />
          )}
      {adding && (
        <WorkCreateDialog
          busy={actions.busy}
          error={actions.error}
          canLeave={Boolean(home.isAdmin || home.isChief)}
          completedWork={home.completedWork ?? []}
          onClose={() => setAdding(false)}
          onCreate={async (body) => {
            if (!home.teamId || !focusStart) return;
            const created = await actions.createIssue({
              ...body,
              teamId: home.teamId,
              ...(body.kind === 'leave' ? { timeboxStart: focusStart } : {}),
            });
            if (created) {
              setAdding(false);
              await onRefresh();
            }
          }}
        />
      )}
    </div>
  );
};

const WorkCreateDialog = ({
  busy,
  error,
  canLeave,
  completedWork,
  onClose,
  onCreate,
}: {
  busy: boolean;
  error: string | null;
  canLeave: boolean;
  completedWork: NishukanCompletedWork[];
  onClose: () => void;
  onCreate: (body: Record<string, unknown>) => Promise<void>;
}) => {
  const [kind, setKind] = useState<'work' | 'leave'>('work');
  const [title, setTitle] = useState('');
  const [size, setSize] = useState('1');
  const suggestion = kind === 'work' ? suggestSize(title, completedWork) : null;
  const [completionText, setCompletionText] = useState('');
  const [checks, setChecks] = useState('');
  return (
    <CustomDialog isOpen onClose={onClose} frame='content'>
      <CustomDialogPanel widthClass='max-w-none'>
        <CustomDialogHeader hasClose onClose={onClose}>
          作業・休暇の追加
        </CustomDialogHeader>
        <CustomDialogBody>
          <form
            className='grid gap-3 text-left'
            onSubmit={(event) => {
              event.preventDefault();
              const labels = checks
                .split('\n')
                .map((line) => line.trim())
                .filter(Boolean);
              if (kind === 'leave') {
                void onCreate({
                  kind: 'leave',
                  title: title.trim() || '休暇',
                  size: Number(size),
                });
                return;
              }
              const done = completionText.trim();
              void onCreate({
                kind: 'work',
                title: title.trim(),
                size: Number(size),
                completionText: done,
                completionMode: 'objective',
                checks: labels.length > 0 ? labels : [done],
              });
            }}
          >
            <fieldset className='m-0 border-0 p-0'>
              <legend className='mb-2 text-dns-14B-130 text-solid-gray-800'>種類</legend>
              <div className='flex flex-wrap gap-6'>
                <label className='flex cursor-pointer items-center gap-3 text-std-18N-160'>
                  <input
                    type='radio'
                    name='work-kind'
                    className='size-6'
                    checked={kind === 'work'}
                    onChange={() => setKind('work')}
                  />
                  作業
                </label>
                <label
                  className={`flex items-center gap-3 text-std-18N-160 ${canLeave ? 'cursor-pointer' : 'text-solid-gray-400'}`}
                >
                  <input
                    type='radio'
                    name='work-kind'
                    className='size-6'
                    checked={kind === 'leave'}
                    disabled={!canLeave}
                    onChange={() => setKind('leave')}
                  />
                  休暇
                </label>
              </div>
            </fieldset>
            <div>
              <Label htmlFor='work-title' size='sm'>
                件名
              </Label>
              <Input
                id='work-title'
                className='w-full'
                value={title}
                placeholder={kind === 'leave' ? '休暇' : 'この期にやることを書きます'}
                required={kind === 'work'}
                onChange={(event) => setTitle(event.target.value)}
              />
            </div>
            <div>
              <Label htmlFor='work-size' size='sm'>
                規模（1 は 1人の1日）
              </Label>
              <select
                id='work-size'
                className={fieldClass}
                value={size}
                onChange={(event) => setSize(event.target.value)}
              >
                {SIZE_OPTIONS.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
              {suggestion && (
                <p className='m-0 mt-2 text-dns-14N-130 text-solid-gray-700'>
                  過去の「{suggestion.title}」は規模 {formatSize(suggestion.size)} で完了しています。
                  {formatSize(suggestion.size) !== size && (
                    <button
                      type='button'
                      className='ml-2 text-blue-900 underline'
                      onClick={() => setSize(formatSize(suggestion.size))}
                    >
                      この規模にする
                    </button>
                  )}
                </p>
              )}
            </div>
            {kind === 'work' && (
              <>
                <div>
                  <div className='flex items-center justify-between gap-2'>
                    <Label htmlFor='work-done' size='sm'>
                      完了条件
                    </Label>
                    <DraftAssist
                      kind='completion'
                      title={title}
                      onResult={(result) => {
                        if (result.completionText) setCompletionText(result.completionText);
                        if (result.checks?.length) setChecks(result.checks.join('\n'));
                      }}
                    />
                  </div>
                  <Input
                    id='work-done'
                    className='w-full'
                    value={completionText}
                    placeholder='終わったときの状態を書きます'
                    required
                    onChange={(event) => setCompletionText(event.target.value)}
                  />
                </div>
                <div>
                  <Label htmlFor='work-checks' size='sm'>
                    完了するためのチェックリスト（1行に1つ）
                  </Label>
                  <textarea
                    id='work-checks'
                    className='min-h-20 w-full rounded-6 border border-solid border-solid-gray-600 p-3 text-std-16N-170'
                    value={checks}
                    placeholder='空欄のときは完了条件を確認項目にします'
                    onChange={(event) => setChecks(event.target.value)}
                  />
                </div>
              </>
            )}
            {error && (
              <p className='m-0 text-dns-16N-130 text-red-800' role='alert'>
                {error}
              </p>
            )}
            <div className='flex justify-end'>
              <Button type='submit' variant='solid-fill' size='sm' disabled={busy}>
                追加
              </Button>
            </div>
          </form>
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};

const WorkPanel = ({
  issue,
  isChief,
  canEditSize,
  busy,
  onClose,
  onSize,
  onStatus,
  onCheck,
  onComplete,
  onComment,
}: {
  issue: NishukanIssue;
  isChief: boolean;
  canEditSize: boolean;
  busy: boolean;
  onClose: () => void;
  onSize: (size: number) => Promise<void>;
  onStatus: (status: string) => Promise<void>;
  onCheck: (checkId: string, done: boolean) => Promise<void>;
  onComplete: () => Promise<void>;
  onComment: (body: string) => Promise<void>;
}) => {
  const [comment, setComment] = useState('');
  const currentSize = formatSize(issue.size ?? 1);
  const [size, setSize] = useState(currentSize);
  const [seenSize, setSeenSize] = useState(currentSize);
  if (seenSize !== currentSize) {
    setSeenSize(currentSize);
    setSize(currentSize);
  }
  const editable = canEditSize && !issue.holidayDate && issue.status !== 'done';
  return (
    <CustomDialog isOpen onClose={onClose} frame='content'>
      <CustomDialogPanel
        widthClass='max-w-none'
        className='max-h-[calc(100dvh-var(--header-height)-2rem)] overflow-y-auto'
      >
        <CustomDialogHeader hasClose onClose={onClose}>
          {issue.title}
        </CustomDialogHeader>
        <CustomDialogBody>
          {projectLabel(issue) && (
            <p className='m-0 text-dns-14B-130 text-blue-900'>{projectLabel(issue)} から作業化</p>
          )}
          <div className='mt-3'>
            <h2 className='m-0 text-std-16B-170'>規模（1 は 1人の1日）</h2>
            {editable ? (
              <select
                className={`${fieldClass} mt-2 max-w-xs`}
                value={size}
                disabled={busy}
                aria-label='規模'
                onChange={(event) => {
                  const next = event.target.value;
                  setSize(next);
                  if (next !== currentSize) void onSize(Number(next));
                }}
              >
                {SIZE_OPTIONS.map((option) => (
                  <option key={option} value={option}>
                    {option}
                  </option>
                ))}
              </select>
            ) : (
              <p className='m-0 mt-1 text-std-16N-170'>{currentSize}</p>
            )}
            <h3 className='m-0 mt-3 text-dns-16B-130'>規模の履歴</h3>
            {(issue.sizeHistory ?? []).length === 0 ? (
              <p className='m-0 mt-1 text-dns-14N-130 text-solid-gray-700'>変更の履歴はまだありません。</p>
            ) : (
              <ul className='m-0 mt-1 list-none p-0 text-dns-14N-130 text-solid-gray-800'>
                {(issue.sizeHistory ?? []).map((item) => (
                  <li key={item.id}>
                    {sizeHistoryText(item.detail)} · {item.actorName || item.actor} · {historyWhen(item.createdAt)}
                  </li>
                ))}
              </ul>
            )}
          </div>
          <div className='mt-3'>
            <h2 className='m-0 text-std-16B-170'>完了条件</h2>
            <p className='m-0 mt-1 text-std-16N-170'>
              {issue.completionText || '完了条件はまだありません。'}
            </p>
            {issue.completionMode === 'chief' && (
              <p className='m-0 mt-1 text-dns-16N-130 text-solid-gray-700'>所属長が完了を決めます。</p>
            )}
          </div>
      {issue.kind !== 'leave' && issue.timeboxStart && issue.status !== 'done' && (
        <div className='mt-3 flex flex-wrap gap-2'>
          {STATUS.filter((item) => item.id !== 'done').map((item) => (
            <Button
              key={item.id}
              variant={issue.status === item.id ? 'solid-fill' : 'outline'}
              size='sm'
              disabled={busy || issue.status === item.id}
              onClick={() => void onStatus(item.id)}
            >
              {item.label}
            </Button>
          ))}
          {isChief && issue.completionMode === 'chief' && (
            <Button variant='solid-fill' size='sm' disabled={busy} onClick={() => void onComplete()}>
              完了にする
            </Button>
          )}
        </div>
      )}
      {issue.checks.length > 0 && (
        <div className='mt-4'>
          <h2 className='m-0 text-std-16B-170'>完了するためのチェックリスト</h2>
          <ul className='m-0 mt-2 list-none p-0'>
          {issue.checks.map((check) => (
            <li key={check.id}>
              <label className='flex cursor-pointer items-center gap-3 text-std-18N-160'>
                <input
                  type='checkbox'
                  className='size-6 shrink-0'
                  checked={check.done}
                  disabled={busy}
                  onChange={(event) => void onCheck(check.id, event.target.checked)}
                />
                {check.label}
              </label>
            </li>
          ))}
          </ul>
        </div>
      )}
      <form
        className='mt-3 flex flex-wrap items-end gap-2'
        onSubmit={(event: FormEvent) => {
          event.preventDefault();
          const body = comment.trim();
          if (!body) return;
          setComment('');
          void onComment(body);
        }}
      >
        <div className='min-w-60 flex-1'>
          <Label htmlFor='timebox-comment' size='sm'>
            コメント
          </Label>
          <Input
            id='timebox-comment'
            className='w-full'
            value={comment}
            onChange={(event) => setComment(event.target.value)}
          />
        </div>
        <Button type='submit' variant='solid-fill' size='sm' disabled={busy || !comment.trim()}>
          追加
        </Button>
      </form>
      {issue.comments.length > 0 && (
        <ul className='m-0 mt-2 list-none p-0 text-dns-16N-130'>
          {issue.comments.map((item) => (
            <li key={item.id}>
              {item.author}: {item.body}
            </li>
          ))}
        </ul>
      )}
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};

const TeamSetup = ({
  home,
  members,
  actions,
  receipt,
  onClose,
  onRefresh,
  onReceipt,
}: {
  home: NishukanHome;
  members: TasklogMember[];
  actions: Actions;
  receipt: string | null;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  onReceipt: (key: string) => void;
}) => {
  const [chief, setChief] = useState(home.chiefUserId ?? '');
  const [headcount, setHeadcount] = useState(String(home.headcount ?? 1));
  const [template, setTemplate] = useState({
    name: '',
    size: '1',
    completionText: '',
    checks: '',
  });

  return (
    <CustomDialog isOpen onClose={onClose} frame='content'>
      <CustomDialogPanel
        widthClass='max-w-none'
        className='max-h-[calc(100dvh-var(--header-height)-2rem)] overflow-y-auto'
      >
        <CustomDialogHeader hasClose onClose={onClose}>
          チームの設定
        </CustomDialogHeader>
        <CustomDialogBody>
    <div className='flex flex-col gap-4 text-left'>
      <section className='rounded-8 border border-solid-gray-420 bg-white p-4'>
        <h2 className='m-0 text-std-18B-160'>所属長とチームの人数</h2>
        <form
          className='mt-3 flex flex-wrap items-end gap-3'
          onSubmit={(event) => {
            event.preventDefault();
            if (!home.teamId) return;
            void (async () => {
              const appointed = chief
                ? await actions.appointChief(home.teamId as string, chief)
                : null;
              const counted = await actions.setHeadcount(home.teamId as string, Number(headcount));
              if (appointed || counted) await onRefresh();
            })();
          }}
        >
          <div>
            <Label htmlFor='timebox-chief' size='sm'>
              所属長
            </Label>
            <select
              id='timebox-chief'
              className={fieldClass}
              value={chief}
              onChange={(event) => setChief(event.target.value)}
            >
              <option value=''>未設定</option>
              {members.map((member) => (
                <option key={member.userId} value={member.userId}>
                  {member.userName || member.userId}
                </option>
              ))}
            </select>
          </div>
          <div>
            <Label htmlFor='timebox-headcount' size='sm'>
              人数
            </Label>
            <Input
              id='timebox-headcount'
              type='number'
              min={1}
              value={headcount}
              onChange={(event) => setHeadcount(event.target.value)}
            />
          </div>
          <Button type='submit' variant='solid-fill' size='sm' disabled={actions.busy || !home.isAdmin}>
            保存
          </Button>
        </form>
        <p className='m-0 mt-2 text-dns-14N-130 text-solid-gray-600'>
          所属長とチームの人数の変更は、チームの管理者が行います。
        </p>
      </section>

      <section className='rounded-8 border border-solid-gray-420 bg-white p-4'>
        <h2 className='m-0 text-std-18B-160'>定型作業</h2>
        <p className='m-0 mt-1 text-dns-14N-130 text-solid-gray-600'>
          毎期くり返す作業の型です。今期に入れると、この箱の作業になります。課題から起こす作業は、課題の画面で作業化します。
        </p>
        <ul className='m-0 mt-3 list-none p-0'>
          {(home.templates ?? []).map((item: NishukanTemplate) => (
            <li key={item.id} className='flex flex-wrap items-center justify-between gap-2 border-b border-solid-gray-420 py-2'>
              <span className='text-std-16N-170'>
                {item.name} · 規模 {formatSize(item.size)}
                {item.hasReceiptKey ? ' · 受付鍵あり' : ''}
              </span>
              <span className='flex gap-2'>
                <Button
                  variant='outline'
                  size='sm'
                  disabled={actions.busy}
                  onClick={() =>
                    void (async () => {
                      const created = await actions.arrive(item.id);
                      if (created) await onRefresh();
                    })()
                  }
                >
                  今期に入れる
                </Button>
                <Button
                  variant='outline'
                  size='sm'
                  disabled={actions.busy || !home.isChief}
                  onClick={() =>
                    void (async () => {
                      const issued = await actions.receiptKey(item.id);
                      if (issued?.receiptKey) {
                        onReceipt(issued.receiptKey);
                        await onRefresh();
                      }
                    })()
                  }
                >
                  受付鍵
                </Button>
              </span>
            </li>
          ))}
        </ul>
        <form
          className='mt-4 grid gap-3'
          onSubmit={(event) => {
            event.preventDefault();
            void (async () => {
              const saved = await actions.createTemplate({
                teamId: home.teamId,
                name: template.name,
                size: Number(template.size),
                completionText: template.completionText,
                completionMode: 'objective',
                checks: template.checks
                  .split('\n')
                  .map((line) => line.trim())
                  .filter(Boolean),
              });
              if (saved) {
                setTemplate((value) => ({ ...value, name: '', completionText: '', checks: '' }));
                await onRefresh();
              }
            })();
          }}
        >
          <div>
            <Label htmlFor='timebox-template-name' size='sm'>
              定型作業の名前
            </Label>
            <Input
              id='timebox-template-name'
              className='w-full'
              value={template.name}
              onChange={(event) => setTemplate((value) => ({ ...value, name: event.target.value }))}
            />
          </div>
          <div>
            <div className='flex items-center justify-between gap-2'>
              <Label htmlFor='timebox-template-done' size='sm'>
                完了条件
              </Label>
              <DraftAssist
                kind='completion'
                title={template.name}
                onResult={(result) => {
                  setTemplate((value) => ({
                    ...value,
                    completionText: result.completionText || value.completionText,
                    checks: result.checks?.length ? result.checks.join('\n') : value.checks,
                  }));
                }}
              />
            </div>
            <Input
              id='timebox-template-done'
              className='w-full'
              value={template.completionText}
              onChange={(event) =>
                setTemplate((value) => ({ ...value, completionText: event.target.value }))
              }
            />
          </div>
          <div>
            <Label htmlFor='timebox-template-checks' size='sm'>
              確認項目（1行に1つ）
            </Label>
            <textarea
              id='timebox-template-checks'
              className='min-h-20 w-full rounded-6 border border-solid border-solid-gray-600 p-3 text-std-16N-170'
              value={template.checks}
              onChange={(event) => setTemplate((value) => ({ ...value, checks: event.target.value }))}
            />
          </div>
          <div className='flex justify-end'>
            <Button type='submit' variant='solid-fill' size='sm' disabled={actions.busy || !home.isChief}>
              定型作業を追加
            </Button>
          </div>
        </form>
        {receipt && (
          <p className='m-0 mt-2 text-dns-16N-130 text-solid-gray-800'>
            受付鍵を発行しました。この場で控えてください。{receipt}
          </p>
        )}
        <p className='m-0 mt-2 text-dns-14N-130 text-solid-gray-600'>
          定型作業の追加は所属長が行います。
        </p>
      </section>
    </div>
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};
