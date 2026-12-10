import type { TasklogIssue, TasklogMember, TasklogStatus } from './types';

export const fieldClass =
  'w-full rounded-4 border border-solid-gray-420 bg-white px-2 py-1 text-dns-14N-130 text-solid-gray-900';

export const surfaceClass = 'rounded-8 border border-solid-gray-300 bg-white text-solid-gray-900';

/** Tasklog / Backlog の状態色。未対応は赤、処理中は青、処理済みは橙、完了は緑。 */
export const statusTone = (key: string) => {
  if (key === 'doing') return { dot: '#2563eb', text: '#1d4ed8', bar: '#93c5fd', barText: '#1e3a8a' };
  if (key === 'resolved') return { dot: '#f97316', text: '#c2410c', bar: '#fdba74', barText: '#9a3412' };
  if (key === 'done') return { dot: '#16a34a', text: '#15803d', bar: '#86efac', barText: '#14532d' };
  return { dot: '#e11d48', text: '#be123c', bar: '#fda4af', barText: '#9f1239' };
};

export const avatarColor = (name: string) => {
  const colors = ['#4f46e5', '#0284c7', '#d97706', '#059669', '#e11d48', '#7c3aed'];
  const sum = [...name].reduce((total, char) => total + char.charCodeAt(0), 0);
  return colors[sum % colors.length];
};

export const priorityMark = (priority: string | null) => {
  if (priority === 'high') return { mark: '↑', label: '高', className: 'text-[#c62828]' };
  if (priority === 'low') return { mark: '↓', label: '低', className: 'text-[#607d8b]' };
  return { mark: '→', label: '中', className: 'text-[#1565c0]' };
};

export const memberName = (
  members: { userId: string; userName?: string }[],
  userId: string | null | undefined,
) => {
  if (!userId) return '';
  return members.find((member) => member.userId === userId)?.userName || userId;
};

export const statusName = (statuses: TasklogStatus[] | undefined, key: string) =>
  statuses?.find((status) => status.key === key)?.name ?? key;

export const parseDay = (iso: string) => {
  const [year, month, day] = iso.slice(0, 10).split('-').map(Number);
  return new Date(year, (month || 1) - 1, day || 1);
};

export const formatDay = (date: Date) => {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${date.getFullYear()}-${month}-${day}`;
};

export const isOverdue = (due: string | null, statusKey: string) =>
  Boolean(due) && statusKey !== 'done' && (due ?? '') < formatDay(new Date());

export const shiftDay = (iso: string | null, days: number) => {
  if (!iso) return null;
  const date = parseDay(iso);
  date.setDate(date.getDate() + days);
  return formatDay(date);
};

export const daySpan = (start: Date, end: Date) =>
  Math.round((end.getTime() - start.getTime()) / 86_400_000);

export const projectRole = (members: TasklogMember[] | undefined, userId: string | undefined) =>
  members?.find((member) => member.userId === userId)?.role;

export const canEditProject = (role: string | undefined, isAdmin: boolean | undefined) =>
  Boolean(isAdmin) || role === 'admin' || role === 'editor' || role === undefined;

export const sortIssues = (issues: TasklogIssue[]) =>
  [...issues].sort((a, b) => (b.updatedAt || b.createdAt || '').localeCompare(a.updatedAt || a.createdAt || ''));
