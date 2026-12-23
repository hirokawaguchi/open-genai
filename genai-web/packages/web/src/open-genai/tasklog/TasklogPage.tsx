import { useState, type FormEvent } from 'react';
import { PiFilePlus } from 'react-icons/pi';
import { useSearchParams } from 'react-router';
import { PageTitle } from '@/components/PageTitle';
import { BreadcrumbsNav } from '@/components/ui/BreadcrumbsNav';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { Label } from '@/components/ui/dads/Label';
import { useRegisteredAppMeta } from '@/features/exapp/hooks/useRegisteredAppMeta';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { LayoutBody } from '@/layout/LayoutBody';
import { TASKLOG_EXAPP_ID } from '@/layout/navItems';
import type { NishukanHome } from '@/open-genai/nishukan/types';
import { IssuePanel } from './IssuePanel';
import { TimeboxPane } from './TimeboxPane';
import { fieldClass, memberName, shiftDay } from './present';
import type { TasklogIssue, TasklogProject } from './types';
import { useTasklogActions, useTasklogConfig, useTasklogHome, useTasklogWiki } from './useTasklog';
import { filterIssues, IssueBoard, IssueGantt, IssueTable, IssueToolbar } from './WorkViews';
import { WikiPane } from './WikiPane';

const TABS = [
  { id: 'projects', label: 'プロジェクト' },
  { id: 'issues', label: '課題' },
  { id: 'board', label: 'ボード' },
  { id: 'gantt', label: 'ガント' },
  { id: 'wiki', label: 'Wiki' },
  { id: 'timebox', label: 'スプリント' },
] as const;

type TasklogView = (typeof TABS)[number]['id'];

const readView = (value: string | null): TasklogView => {
  if (value === 'list') return 'issues';
  if (TABS.some((tab) => tab.id === value)) return value as TasklogView;
  return 'projects';
};

const tabClass = (selected: boolean) =>
  selected
    ? 'whitespace-nowrap border-b-2 border-blue-900 px-3 py-2 text-std-16B-150 text-blue-900'
    : 'whitespace-nowrap px-3 py-2 text-std-16N-170 text-solid-gray-700 hover:text-blue-900';

/**
 * 課題管理。プロジェクト一覧から入り、課題・ボード・ガント・Wiki・スプリントをタブで切り替える。
 */
export const TasklogPage = () => {
  const [params, setParams] = useSearchParams();
  const view = readView(params.get('view'));
  const projectParam = params.get('project');
  const { documentTitle, title, description } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    TASKLOG_EXAPP_ID,
    '課題管理',
    '課題を掲げ、ボードとガントで進め、今期の作業としてスプリントに入れます。',
  );
  const { isLoading: configLoading, unavailable, error: configError } = useTasklogConfig();
  const [teamId, setTeamId] = useState<string | null>(null);
  const { home, isLoading, loadError, mutate } = useTasklogHome(teamId, !unavailable);
  const actions = useTasklogActions();
  const [keyword, setKeyword] = useState('');
  const [status, setStatus] = useState('');
  const [assignee, setAssignee] = useState('');
  const [creating, setCreating] = useState(false);
  const [createStatus, setCreateStatus] = useState<string | null>(null);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [membersFor, setMembersFor] = useState<string | null>(null);
  const [names, setNames] = useState<Record<string, string>>({});

  const openView = (next: TasklogView, projectId = projectParam) => {
    const query: Record<string, string> = {};
    if (projectId) query.project = projectId;
    if (next !== 'projects') query.view = next;
    setParams(query);
  };

  const projects = home?.generalProjects ?? [];
  const project = projects.find((item) => item.id === projectParam) ?? null;
  const issues = (home?.generalIssues ?? []).filter((issue) => issue.projectId === project?.id);
  const filtered = filterIssues(issues, keyword, status, assignee);
  const selected = issues.find((issue) => issue.id === selectedId) ?? null;
  const members = home?.members ?? [];
  const role = project?.members.find((member) => member.userId === home?.userId)?.role;
  const canEdit = Boolean(project) && role !== 'viewer' && Boolean(home?.isMember || home?.isAdmin || role);
  const wikiOn = view === 'wiki' && Boolean(project);
  const wiki = useTasklogWiki(project?.id ?? null, wikiOn && !unavailable);

  const refresh = async () => {
    await mutate();
  };

  const onCreateProject = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!home?.teamId) return;
    const form = new FormData(event.currentTarget);
    const created = (await actions.createProject({
      teamId: home.teamId,
      key: String(form.get('key') || ''),
      name: String(form.get('name') || ''),
      cadence: 'general',
    })) as { id?: string } | null;
    if (!created?.id) return;
    event.currentTarget.reset();
    await refresh();
  };

  const onRenameProject = async (item: TasklogProject) => {
    const next = (names[item.id] ?? item.name).trim();
    if (!next || next === item.name) return;
    const saved = await actions.updateProject(item.id, { name: next });
    if (saved) await refresh();
  };

  const onDeleteProject = async (item: TasklogProject) => {
    if (!window.confirm(`「${item.name}」を削除しますか？`)) return;
    const removed = await actions.deleteProject(item.id);
    if (removed) {
      if (projectParam === item.id) openView('projects', null);
      await refresh();
    }
  };

  const startCreate = (statusKey: string | null) => {
    setCreateStatus(statusKey);
    setSelectedId(null);
    setCreating(true);
  };

  const onCreateIssue = async (body: Record<string, unknown>) => {
    const created = await actions.createIssue(body);
    if (!created) return;
    await refresh();
    setCreating(false);
    setSelectedId(created.id);
  };

  const onPatch = async (issue: TasklogIssue, body: Record<string, unknown>) => {
    const updated = await actions.updateIssue(issue.id, body);
    if (updated) await refresh();
  };

  const onComment = async (issue: TasklogIssue, body: string) => {
    const updated = await actions.comment(issue.id, body);
    if (updated) await refresh();
  };

  return (
    <LayoutBody>
      <main className='mx-auto flex w-full max-w-(--page-width) flex-col gap-3 px-4 py-2 lg:px-6'>
        <PageTitle title={documentTitle} />
        <div className='shrink-0'>
          <BreadcrumbsNav
            items={[
              { label: 'ホーム', to: '/' },
              { label: title },
            ]}
          />
          <div className='mt-1 flex min-w-0 items-center gap-3'>
            <h1 className='m-0 min-w-0 shrink-0 text-std-16B-170 text-solid-gray-900'>{title}</h1>
            {description ? (
              <p
                className='m-0 min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600'
                title={description}
              >
                {description}
              </p>
            ) : null}
          </div>
        </div>
        <div className='overflow-x-auto border-b border-solid-gray-300' role='tablist' aria-label='課題管理'>
          <div className='flex w-max min-w-full gap-1'>
            {TABS.map((tab) => (
              <button
                key={tab.id}
                type='button'
                role='tab'
                aria-selected={view === tab.id}
                className={tabClass(view === tab.id)}
                onClick={() => {
                  setCreating(false);
                  setSelectedId(null);
                  openView(tab.id);
                }}
              >
                {tab.label}
              </button>
            ))}
          </div>
        </div>
        {(configLoading || (isLoading && !home)) && <p className='text-dns-16N-130'>読み込み中…</p>}
        {(unavailable || home?.enabled === false) && (
          <p className='text-dns-16N-130 text-solid-gray-800' role='alert'>
            {loadError ||
              configError ||
              '課題管理はまだ有効になっていません。`docker compose --profile tasklog up -d` で起動してください。'}
          </p>
        )}
        {loadError && !unavailable && (
          <p className='m-0 text-dns-16N-130 text-red-800' role='alert'>
            {loadError}
          </p>
        )}
        {actions.error && (
          <p className='m-0 text-dns-16N-130 text-red-800' role='alert'>
            {actions.error}
          </p>
        )}
        {home && !unavailable && view === 'projects' && (
          <section className='flex flex-col gap-3 py-4'>
            <div className='flex flex-wrap items-end justify-between gap-2'>
              <h2 className='m-0 text-std-18B-160 text-solid-gray-900'>プロジェクト一覧</h2>
              <div className='flex flex-wrap items-end gap-2'>
                {(home.teams?.length ?? 0) > 1 && (
                  <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                    チーム
                    <select
                      aria-label='チーム'
                      className='h-10 rounded-8 border border-solid-gray-600 bg-white px-3 text-dns-14N-130'
                      value={home.teamId ?? ''}
                      onChange={(event) => {
                        setTeamId(event.target.value);
                        setMembersFor(null);
                        openView('projects', null);
                      }}
                    >
                      {home.teams?.map((team) => (
                        <option key={team.teamId} value={team.teamId}>
                          {team.teamName}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                <form className='flex flex-wrap items-end gap-2' onSubmit={onCreateProject}>
                  <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                    新規プロジェクト名
                    <Input name='name' required blockSize='sm' className='w-64' />
                  </label>
                  <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                    記号
                    <Input name='key' required blockSize='sm' className='w-24' placeholder='TASK' />
                  </label>
                  <Button type='submit' variant='solid-fill' size='sm' disabled={actions.busy || !home.teamId}>
                    <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                      <PiFilePlus className='size-4' aria-hidden={true} />
                      作成
                    </span>
                  </Button>
                </form>
              </div>
            </div>
            <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
              <table className='w-full min-w-[48rem] border-collapse text-dns-14N-130'>
                <thead>
                  <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                    <th className='w-28 px-3 py-2 font-normal'>記号</th>
                    <th className='px-3 py-2 font-normal'>プロジェクト名</th>
                    <th className='w-24 px-3 py-2 font-normal'>課題</th>
                    <th className='px-3 py-2 text-right font-normal'>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {projects.length === 0 && (
                    <tr>
                      <td colSpan={4} className='px-3 py-6 text-center text-solid-gray-500'>
                        プロジェクトがありません。右上から新規作成してください。
                      </td>
                    </tr>
                  )}
                  {projects.map((item) => {
                    const count = (home.generalIssues ?? []).filter((issue) => issue.projectId === item.id).length;
                    return (
                      <tr key={item.id} className='border-b border-solid-gray-200'>
                        <td className='px-3 py-2 font-bold text-blue-900'>{item.key}</td>
                        <td className='px-3 py-2'>
                          {home.isAdmin ? (
                            <Input
                              blockSize='sm'
                              className='w-full min-w-0'
                              aria-label='プロジェクト名'
                              value={names[item.id] ?? item.name}
                              onChange={(event) => setNames((current) => ({ ...current, [item.id]: event.target.value }))}
                              onBlur={() => void onRenameProject(item)}
                            />
                          ) : (
                            item.name
                          )}
                        </td>
                        <td className='px-3 py-2 text-solid-gray-600'>{count}</td>
                        <td className='px-3 py-2 text-right'>
                          <div className='inline-flex gap-2'>
                            {home.isAdmin && (
                              <Button
                                type='button'
                                variant='outline'
                                size='xs'
                                onClick={() => setMembersFor((current) => (current === item.id ? null : item.id))}
                              >
                                メンバー
                              </Button>
                            )}
                            <Button type='button' variant='solid-fill' size='xs' onClick={() => openView('issues', item.id)}>
                              開く
                            </Button>
                            {home.isAdmin && (
                              <Button
                                type='button'
                                variant='outline'
                                size='xs'
                                disabled={actions.busy}
                                onClick={() => void onDeleteProject(item)}
                              >
                                削除
                              </Button>
                            )}
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            {membersFor && (
              <MemberForm
                project={projects.find((item) => item.id === membersFor) ?? null}
                directory={home.members ?? []}
                busy={actions.busy}
                onClose={() => setMembersFor(null)}
                onAdd={async (userId, memberRole) => {
                  const saved = await actions.addMember(membersFor, userId, memberRole);
                  if (saved) await refresh();
                }}
              />
            )}
          </section>
        )}
        {home && !unavailable && view !== 'projects' && view !== 'timebox' && !project && (
          <div className='my-4 rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
            「プロジェクト」タブからプロジェクトを開いてください。
          </div>
        )}
        {home && !unavailable && project && view !== 'projects' && view !== 'timebox' && (
          <div className='flex flex-col gap-3 rounded-8 bg-[#f3f4f6] p-3'>
            <div className='flex items-center gap-2'>
              <span className='grid size-8 place-items-center rounded-6 bg-blue-900 text-dns-14B-130 text-white'>
                {project.key.slice(0, 2)}
              </span>
              <h2 className='m-0 text-std-18B-160 text-solid-gray-900'>
                {project.name} <span className='font-normal text-solid-gray-600'>({project.key})</span>
              </h2>
            </div>
            {(view === 'issues' || view === 'board' || view === 'gantt') && (
                  <div className='flex flex-col gap-3'>
                    <IssueToolbar
                      project={project}
                      keyword={keyword}
                      status={status}
                      assignee={assignee}
                      members={members}
                      count={filtered.length}
                      canEdit={canEdit}
                      onKeyword={setKeyword}
                      onStatus={setStatus}
                      onAssignee={setAssignee}
                      onAdd={() => startCreate(null)}
                    />
                    {view === 'issues' && (
                      <IssueTable
                        project={project}
                        issues={filtered}
                        members={members}
                        onOpen={(issue) => {
                          setCreating(false);
                          setSelectedId(issue.id);
                        }}
                      />
                    )}
                    {view === 'board' && (
                      <IssueBoard
                        project={project}
                        issues={filtered}
                        members={members}
                        canEdit={canEdit}
                        onOpen={(issue) => {
                          setCreating(false);
                          setSelectedId(issue.id);
                        }}
                        onMove={(issue, next) => void onPatch(issue, { status: next })}
                        onAdd={(next) => startCreate(next)}
                      />
                    )}
                    {view === 'gantt' && (
                      <IssueGantt
                        project={project}
                        issues={filtered}
                        members={members}
                        canEdit={canEdit}
                        onOpen={(issue) => {
                          setCreating(false);
                          setSelectedId(issue.id);
                        }}
                        onShift={(issue, days) =>
                          void onPatch(issue, {
                            startDate: shiftDay(issue.startDate, days),
                            dueDate: shiftDay(issue.dueDate, days),
                          })
                        }
                      />
                    )}
                  </div>
                )}
                {(creating || selected) && (view === 'issues' || view === 'board' || view === 'gantt') && (
                  <IssuePanel
                    project={project}
                    issue={creating ? null : selected}
                    members={members}
                    canEdit={canEdit}
                    busy={actions.busy}
                    initialStatus={createStatus}
                    currentBoxStart={home.boxes?.current?.start ?? null}
                    onClose={() => {
                      setCreating(false);
                      setSelectedId(null);
                    }}
                    onCreate={onCreateIssue}
                    onPatch={onPatch}
                    onComment={onComment}
                    onMaterialize={async (target) => {
                      const saved = await actions.materialize(target.id);
                      if (saved) await refresh();
                    }}
                  />
                )}
                {view === 'wiki' && (
                  <WikiPane
                    pages={wiki.pages}
                    canEdit={canEdit}
                    busy={actions.busy}
                    onCreate={async (pageTitle, body, pageTags) => {
                      const created = await actions.createWiki(project.id, {
                        title: pageTitle,
                        body,
                        tags: pageTags,
                      });
                      if (created) await wiki.mutate();
                      return created;
                    }}
                    onSave={async (page, pageTitle, body, pageTags) => {
                      const saved = await actions.updateWiki(page.id, {
                        title: pageTitle,
                        body,
                        tags: pageTags,
                      });
                      if (saved) await wiki.mutate();
                    }}
                    onDelete={async (page) => {
                      const removed = await actions.deleteWiki(page.id);
                      if (removed) await wiki.mutate();
                    }}
                  />
                )}
          </div>
        )}
        {wiki.loadError && view === 'wiki' && (
          <p className='m-0 text-dns-16N-130 text-red-800' role='alert'>
            {wiki.loadError}
          </p>
        )}
        {home && !unavailable && view === 'timebox' && (
          <TimeboxPane
            home={home as NishukanHome}
            members={home.members ?? []}
            actions={actions}
            onRefresh={refresh}
          />
        )}
      </main>
    </LayoutBody>
  );
};

const MemberForm = ({
  project,
  directory,
  busy,
  onAdd,
  onClose,
}: {
  project: TasklogProject | null;
  directory: { userId: string; userName?: string }[];
  busy: boolean;
  onAdd: (userId: string, role: string) => Promise<void>;
  onClose: () => void;
}) => {
  if (!project) return null;
  return (
    <CustomDialog isOpen onClose={onClose}>
      <CustomDialogPanel widthClass='max-w-md'>
        <CustomDialogHeader hasClose onClose={onClose}>
          {project.key} のメンバー
        </CustomDialogHeader>
        <CustomDialogBody>
          <form
            className='grid gap-2'
            onSubmit={(event) => {
              event.preventDefault();
              const form = new FormData(event.currentTarget);
              void onAdd(String(form.get('userId') || ''), String(form.get('role') || 'editor'));
              event.currentTarget.reset();
            }}
          >
            <p className='m-0 text-dns-14N-130'>
              {project.members
                .map((member) => `${memberName(directory, member.userId)}（${member.role}）`)
                .join('、') || 'まだ追加していません。'}
            </p>
            <Label htmlFor='tasklog-member' size='sm'>
              利用者 ID
            </Label>
            <input id='tasklog-member' name='userId' className={fieldClass} required />
            <Label htmlFor='tasklog-role' size='sm'>
              役割
            </Label>
            <select id='tasklog-role' name='role' className={fieldClass} defaultValue='editor'>
              <option value='admin'>管理</option>
              <option value='editor'>編集</option>
              <option value='viewer'>閲覧</option>
            </select>
            <Button type='submit' size='sm' variant='solid-fill' disabled={busy}>
              加える
            </Button>
          </form>
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};
