import { useMemo, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import {
  avatarColor,
  daySpan,
  formatDay,
  isOverdue,
  memberName,
  parseDay,
  priorityMark,
  shiftDay,
  sortIssues,
  statusName,
  statusTone,
} from './present';
import type { TasklogIssue, TasklogProject } from './types';

type Member = { userId: string; userName: string };

const matches = (issue: TasklogIssue, keyword: string, status: string, assignee: string) => {
  if (status && issue.status !== status) return false;
  if (assignee && (issue.assignee || '') !== assignee) return false;
  const text = `${issue.issueKey} ${issue.title} ${issue.body}`.toLowerCase();
  return !keyword || text.includes(keyword.toLowerCase());
};

export const Person = ({ name, compact = false }: { name: string; compact?: boolean }) => (
  <span className='inline-flex min-w-0 items-center gap-1.5'>
    <span
      className='inline-grid size-6 shrink-0 place-items-center rounded-full text-[11px] font-bold text-white'
      style={{ background: avatarColor(name || '?') }}
    >
      {(name || '?').slice(0, 1)}
    </span>
    {!compact && <span className='truncate'>{name}</span>}
  </span>
);

const StatusMark = ({ statusKey, label }: { statusKey: string; label: string }) => {
  const tone = statusTone(statusKey);
  return (
    <span className='inline-flex items-center gap-1.5 whitespace-nowrap text-dns-14N-130' style={{ color: tone.text }}>
      <span className='size-2 shrink-0 rounded-full' style={{ background: tone.dot }} />
      {label}
    </span>
  );
};

const pillClass = (selected: boolean) =>
  selected
    ? 'rounded-full bg-blue-900 px-3 py-1 text-dns-14N-130 text-white'
    : 'rounded-full border border-solid-gray-300 bg-white px-3 py-1 text-dns-14N-130 text-solid-gray-800 hover:border-blue-900';

export const IssueToolbar = ({
  project,
  keyword,
  status,
  assignee,
  members,
  count,
  canEdit,
  onKeyword,
  onStatus,
  onAssignee,
  onAdd,
}: {
  project: TasklogProject;
  keyword: string;
  status: string;
  assignee: string;
  members: Member[];
  count: number;
  canEdit: boolean;
  onKeyword: (value: string) => void;
  onStatus: (value: string) => void;
  onAssignee: (value: string) => void;
  onAdd: () => void;
}) => (
  <div className='flex flex-col gap-2'>
    <div className='flex flex-wrap items-center gap-2'>
      <span className='text-dns-14N-130 text-solid-gray-600'>状態</span>
      <button type='button' className={pillClass(status === '')} onClick={() => onStatus('')}>
        すべて
      </button>
      {project.statuses.map((item) => (
        <button
          key={item.key}
          type='button'
          className={pillClass(status === item.key)}
          onClick={() => onStatus(item.key)}
        >
          {item.name}
        </button>
      ))}
      <select
        aria-label='担当者で絞る'
        className='ml-auto h-10 rounded-8 border border-solid-gray-600 bg-white px-3 text-dns-14N-130'
        value={assignee}
        onChange={(event) => onAssignee(event.target.value)}
      >
        <option value=''>すべての担当者</option>
        {members.map((member) => (
          <option key={member.userId} value={member.userId}>
            {member.userName}
          </option>
        ))}
      </select>
      <Input
        aria-label='課題を検索'
        blockSize='sm'
        className='w-48'
        placeholder='キーワードを入力'
        value={keyword}
        onChange={(event) => onKeyword(event.target.value)}
      />
      {canEdit && (
        <Button type='button' size='sm' variant='solid-fill' onClick={onAdd}>
          課題の追加
        </Button>
      )}
    </div>
    <p className='m-0 text-dns-14N-130 text-solid-gray-600'>全 {count} 件</p>
  </div>
);

export const IssueTable = ({
  project,
  issues,
  members,
  onOpen,
}: {
  project: TasklogProject;
  issues: TasklogIssue[];
  members: Member[];
  onOpen: (issue: TasklogIssue) => void;
}) => (
  <div className='overflow-x-auto rounded-8 border border-solid-gray-200 bg-white'>
    <table className='w-full min-w-[56rem] border-collapse text-dns-14N-130'>
      <thead>
        <tr className='border-b border-solid-gray-200 text-left text-solid-gray-600'>
          {['キー', '件名', '担当者', '状態', '優先度', '登録日', '期限日'].map((label) => (
            <th key={label} className='px-3 py-2 font-normal'>
              {label}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {issues.length === 0 && (
          <tr>
            <td colSpan={7} className='px-3 py-8 text-center text-solid-gray-500'>
              この条件の課題はありません。
            </td>
          </tr>
        )}
        {issues.map((issue) => {
          const priority = priorityMark(issue.priority);
          const assigneeName = memberName(members, issue.assignee);
          const overdue = isOverdue(issue.dueDate, issue.status);
          return (
            <tr
              key={issue.id}
              role='button'
              aria-label={`${issue.issueKey} ${issue.title}`}
              className='cursor-pointer border-b border-solid-gray-200 hover:bg-solid-gray-50'
              tabIndex={0}
              onClick={() => onOpen(issue)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') {
                  event.preventDefault();
                  onOpen(issue);
                }
              }}
            >
              <td className='px-3 py-2 text-blue-900'>{issue.issueKey}</td>
              <td className='px-3 py-2 text-blue-900'>{issue.title}</td>
              <td className='px-3 py-2'>
                {assigneeName ? <Person name={assigneeName} /> : <span className='text-solid-gray-500'>—</span>}
              </td>
              <td className='px-3 py-2'>
                <StatusMark statusKey={issue.status} label={statusName(project.statuses, issue.status)} />
              </td>
              <td className={`px-3 py-2 ${priority.className}`}>
                {priority.mark} {priority.label}
              </td>
              <td className='px-3 py-2 text-solid-gray-700'>{(issue.createdAt || '').slice(0, 10) || '—'}</td>
              <td className={`px-3 py-2 ${overdue ? 'font-bold text-red-700' : 'text-solid-gray-700'}`}>
                {issue.dueDate || '—'}
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  </div>
);

export const IssueBoard = ({
  project,
  issues,
  members,
  canEdit,
  onOpen,
  onMove,
  onAdd,
}: {
  project: TasklogProject;
  issues: TasklogIssue[];
  members: Member[];
  canEdit: boolean;
  onOpen: (issue: TasklogIssue) => void;
  onMove: (issue: TasklogIssue, status: string) => void;
  onAdd: (status: string) => void;
}) => {
  const [over, setOver] = useState<string | null>(null);
  return (
    <div className='flex gap-3 overflow-x-auto pb-2'>
      {project.statuses.map((column) => {
        const cards = issues.filter((issue) => issue.status === column.key);
        const tone = statusTone(column.key);
        return (
          <section
            key={column.key}
            className={`flex w-72 shrink-0 flex-col gap-2 rounded-8 border bg-white p-2 shadow-sm ${
              over === column.key ? 'border-blue-900' : 'border-solid-gray-200'
            }`}
            onDragOver={(event) => {
              if (!canEdit) return;
              event.preventDefault();
              setOver(column.key);
            }}
            onDragLeave={() => setOver((current) => (current === column.key ? null : current))}
            onDrop={(event) => {
              event.preventDefault();
              setOver(null);
              const id = event.dataTransfer.getData('text/plain');
              const issue = issues.find((item) => item.id === id);
              if (issue && issue.status !== column.key) onMove(issue, column.key);
            }}
          >
            <header className='flex items-center gap-2 px-1 py-1'>
              <span className='size-2 rounded-full' style={{ background: tone.dot }} />
              <h2 className='m-0 text-std-16B-170' style={{ color: tone.text }}>
                {column.name}
              </h2>
              <span className='text-dns-14N-130 text-solid-gray-600'>{cards.length}</span>
              {canEdit && (
                <button
                  type='button'
                  className='ml-auto grid size-6 place-items-center rounded-full text-solid-gray-600 hover:bg-solid-gray-100'
                  aria-label={`${column.name}に課題を追加`}
                  onClick={() => onAdd(column.key)}
                >
                  +
                </button>
              )}
            </header>
            {cards.map((issue) => {
              const assigneeName = memberName(members, issue.assignee);
              const overdue = isOverdue(issue.dueDate, issue.status);
              return (
                <article key={issue.id} className='rounded-8 border border-solid-gray-200 bg-white hover:border-blue-900'>
                  <button
                    type='button'
                    draggable={canEdit}
                    className='flex w-full cursor-pointer flex-col gap-2 p-3 text-left'
                    onClick={() => onOpen(issue)}
                    onDragStart={(event) => event.dataTransfer.setData('text/plain', issue.id)}
                  >
                    <span className='text-dns-14B-130 text-blue-900'>{issue.issueKey}</span>
                    <span className='text-std-16N-170 text-solid-gray-900'>{issue.title}</span>
                    <span className='flex items-center justify-between gap-2 text-dns-14N-130'>
                      {assigneeName ? <Person name={assigneeName} compact /> : <span />}
                      <span className={overdue ? 'font-bold text-red-700' : 'text-solid-gray-600'}>
                        {issue.dueDate || ''}
                      </span>
                    </span>
                  </button>
                </article>
              );
            })}
          </section>
        );
      })}
    </div>
  );
};

const DAY_WIDTH = 36;

export const IssueGantt = ({
  project,
  issues,
  members,
  canEdit,
  onOpen,
  onShift,
}: {
  project: TasklogProject;
  issues: TasklogIssue[];
  members: Member[];
  canEdit: boolean;
  onOpen: (issue: TasklogIssue) => void;
  onShift: (issue: TasklogIssue, days: number) => void;
}) => {
  const [scale, setScale] = useState<'day' | 'week'>('day');
  const [drag, setDrag] = useState<{ id: string; origin: number; delta: number } | null>(null);
  const dated = sortIssues(issues.filter((issue) => issue.startDate || issue.dueDate));
  const open = sortIssues(issues.filter((issue) => !issue.startDate && !issue.dueDate));
  const range = useMemo(() => {
    const today = new Date();
    today.setHours(0, 0, 0, 0);
    let start = new Date(today);
    let end = new Date(today);
    end.setDate(end.getDate() + 20);
    dated.forEach((issue) => {
      const stamps = [issue.startDate, issue.dueDate].filter((value): value is string => Boolean(value));
      stamps.forEach((stamp) => {
        const day = parseDay(stamp);
        if (day < start) start = day;
        if (day > end) end = day;
      });
    });
    start.setDate(start.getDate() - 1);
    end.setDate(end.getDate() + 3);
    return { start, end, today };
  }, [dated]);
  const total = Math.max(1, daySpan(range.start, range.end));
  const cell = scale === 'day' ? DAY_WIDTH : 18;
  const width = cell * (total + 1);
  const leftOf = (iso: string) => daySpan(range.start, parseDay(iso)) * cell;
  const todayKey = formatDay(range.today);

  return (
    <div className='flex flex-col gap-2'>
      <div className='flex flex-wrap items-center justify-end gap-3'>
        <p className='m-0 mr-auto text-dns-14N-130 text-solid-gray-600'>
          開始・期限日が未設定の課題 {open.length} 件
        </p>
        <label className='flex items-center gap-2 text-dns-14N-130 text-solid-gray-700'>
          スケール
          <select
            aria-label='スケール'
            className='h-10 rounded-8 border border-solid-gray-600 bg-white px-3'
            value={scale}
            onChange={(event) => setScale(event.target.value === 'week' ? 'week' : 'day')}
          >
            <option value='day'>日</option>
            <option value='week'>週</option>
          </select>
        </label>
      </div>
      <div className='overflow-x-auto rounded-8 border border-solid-gray-200 bg-white'>
        <div style={{ minWidth: 280 + width }}>
          <div className='grid border-b border-solid-gray-200 text-dns-14N-130 text-solid-gray-600' style={{ gridTemplateColumns: `16rem 7rem 6rem ${width}px` }}>
            <div className='px-3 py-2'>件名</div>
            <div className='px-3 py-2'>担当者</div>
            <div className='px-3 py-2'>状態</div>
            <div className='relative h-8'>
              {Array.from({ length: total + 1 }, (_, index) => {
                const day = new Date(range.start);
                day.setDate(day.getDate() + index);
                const key = formatDay(day);
                const show = scale === 'day' || index % 7 === 0;
                if (!show) return null;
                const today = key === todayKey;
                return (
                  <span
                    key={key}
                    className={`absolute top-1 rounded-4 px-1 ${today ? 'bg-orange-100 font-bold text-orange-800' : ''}`}
                    style={{ left: index * cell }}
                  >
                    {day.getDate()}
                  </span>
                );
              })}
            </div>
          </div>
          {dated.map((issue) => {
            const delta = drag?.id === issue.id ? drag.delta : 0;
            const start = shiftDay(issue.startDate || issue.dueDate, delta);
            const due = shiftDay(issue.dueDate || issue.startDate, delta);
            const barStart = start ? leftOf(start) : 0;
            const barEnd = due ? leftOf(due) + cell : barStart + cell;
            const tone = statusTone(issue.status);
            const assigneeName = memberName(members, issue.assignee);
            return (
              <div
                key={issue.id}
                className='grid cursor-pointer border-t border-solid-gray-200 hover:bg-solid-gray-50'
                style={{ gridTemplateColumns: `16rem 7rem 6rem ${width}px` }}
                onClick={() => onOpen(issue)}
              >
                <button
                  type='button'
                  className='cursor-pointer truncate px-3 py-2 text-left text-dns-14N-130 text-blue-900 hover:underline'
                  onClick={(event) => {
                    event.stopPropagation();
                    onOpen(issue);
                  }}
                >
                  {issue.title}
                </button>
                <div className='flex items-center px-3'>
                  {assigneeName ? <Person name={assigneeName} compact /> : null}
                </div>
                <div className='flex items-center px-3'>
                  <StatusMark statusKey={issue.status} label={statusName(project.statuses, issue.status)} />
                </div>
                <div className='relative h-10' onClick={(event) => event.stopPropagation()}>
                  <span
                    className='absolute inset-y-0 w-px bg-orange-400'
                    style={{ left: leftOf(todayKey) + cell / 2 }}
                  />
                  <button
                    type='button'
                    aria-label={`${issue.issueKey} の期間`}
                    className='absolute top-2 h-6 truncate rounded-4 px-2 text-left text-dns-14N-130'
                    style={{
                      left: barStart,
                      width: Math.max(cell, barEnd - barStart),
                      background: tone.bar,
                      color: tone.barText,
                    }}
                    onClick={() => {
                      if (drag?.id === issue.id && drag.delta !== 0) return;
                      onOpen(issue);
                    }}
                    onPointerDown={(event) => {
                      if (!canEdit) return;
                      event.currentTarget.setPointerCapture(event.pointerId);
                      setDrag({ id: issue.id, origin: event.clientX, delta: 0 });
                    }}
                    onPointerMove={(event) => {
                      if (drag?.id !== issue.id) return;
                      setDrag({
                        id: issue.id,
                        origin: drag.origin,
                        delta: Math.round((event.clientX - drag.origin) / cell),
                      });
                    }}
                    onPointerUp={() => {
                      if (drag?.id === issue.id && drag.delta !== 0) onShift(issue, drag.delta);
                      setDrag(null);
                    }}
                  >
                    {issue.issueKey} {issue.title}
                  </button>
                </div>
              </div>
            );
          })}
          {dated.length === 0 && (
            <p className='m-0 px-3 py-6 text-dns-14N-130 text-solid-gray-600'>
              開始日か期限日のある課題がまだありません。課題を開いて日付を入れると、ここに棒が出ます。
            </p>
          )}
        </div>
      </div>
      {open.length > 0 && (
        <p className='m-0 flex flex-wrap gap-x-3 text-dns-14N-130'>
          {open.map((issue) => (
            <button key={issue.id} type='button' className='text-blue-900' onClick={() => onOpen(issue)}>
              {issue.issueKey} {issue.title}
            </button>
          ))}
        </p>
      )}
    </div>
  );
};

export const filterIssues = (
  issues: TasklogIssue[],
  keyword: string,
  status: string,
  assignee: string,
) => sortIssues(issues.filter((issue) => matches(issue, keyword, status, assignee)));
