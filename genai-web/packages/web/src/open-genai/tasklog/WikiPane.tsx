import { useEffect, useMemo, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { Label } from '@/components/ui/dads/Label';
import { ExAppUsageMarkdownRenderer } from '@/features/exapp/components/ExAppUsageMarkdownRenderer';
import { DraftAssist } from './DraftAssist';
import { fieldClass } from './present';
import type { TasklogWikiPage } from './types';

const depth = (page: TasklogWikiPage) => (page.title.match(/\//g) || []).length;

const chipClass = (selected: boolean) =>
  selected
    ? 'rounded-full bg-blue-900 px-2 py-0.5 text-dns-14N-130 text-white'
    : 'rounded-full border border-solid-gray-300 bg-white px-2 py-0.5 text-dns-14N-130 text-blue-900 hover:border-blue-900';

/**
 * Wiki。Tasklog と同じく左が本文、右が検索・タグ・ページ一覧。
 * 階層はページ名のスラッシュ（例: 設計/API仕様）で表す。
 */
export const WikiPane = ({
  pages,
  canEdit,
  busy,
  onCreate,
  onSave,
  onDelete,
}: {
  pages: TasklogWikiPage[];
  canEdit: boolean;
  busy: boolean;
  onCreate: (title: string, body: string, tags: string) => Promise<TasklogWikiPage | null>;
  onSave: (page: TasklogWikiPage, title: string, body: string, tags: string) => Promise<void>;
  onDelete: (page: TasklogWikiPage) => Promise<void>;
}) => {
  const [selectedId, setSelectedId] = useState<string | null>(pages[0]?.id ?? null);
  const [mode, setMode] = useState<'view' | 'edit' | 'new'>('view');
  const [query, setQuery] = useState('');
  const [activeTag, setActiveTag] = useState('');
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [tags, setTags] = useState('');
  const [pagesOpen, setPagesOpen] = useState(true);
  const [tagsOpen, setTagsOpen] = useState(true);
  const selected = pages.find((page) => page.id === selectedId) ?? pages[0] ?? null;

  useEffect(() => {
    if (mode === 'new' || !selected) return;
    setTitle(selected.title);
    setBody(selected.body);
    setTags((selected.tags ?? []).join(', '));
  }, [mode, selected]);

  const tagCounts = useMemo(() => {
    const counts = new Map<string, number>();
    pages.forEach((page) => {
      (page.tags ?? []).forEach((tag) => counts.set(tag, (counts.get(tag) ?? 0) + 1));
    });
    return [...counts.entries()];
  }, [pages]);

  const needle = query.trim().toLowerCase();
  const listed = pages.filter((page) => {
    if (activeTag && !(page.tags ?? []).includes(activeTag)) return false;
    if (!needle) return true;
    const hay = `${page.title}\n${page.body}\n${(page.tags ?? []).join(' ')}`.toLowerCase();
    return hay.includes(needle);
  });

  const startNew = () => {
    setMode('new');
    setTitle('');
    setBody('');
    setTags('');
  };

  const saveNew = async () => {
    const created = await onCreate(title.trim(), body, tags);
    if (!created) return;
    setSelectedId(created.id);
    setMode('view');
  };

  const saveEdit = async () => {
    if (!selected) return;
    await onSave(selected, title.trim(), body, tags);
    setMode('view');
  };

  return (
    <div className='grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_17.5rem]'>
      <div className='flex min-w-0 flex-col gap-3'>
        <div className='flex items-center justify-between gap-2'>
          <h2 className='m-0 text-std-18B-160 text-solid-gray-900'>Wiki</h2>
          {canEdit && mode !== 'new' && (
            <Button type='button' size='sm' variant='outline' onClick={startNew}>
              + Wikiの追加
            </Button>
          )}
        </div>

        {mode === 'new' && (
          <form
            className='flex flex-col gap-3 rounded-8 border border-solid-gray-200 bg-white p-4'
            onSubmit={(event) => {
              event.preventDefault();
              void saveNew();
            }}
          >
            <h3 className='m-0 text-std-16B-170'>新しいWikiページの作成</h3>
            <Label htmlFor='wiki-new-title' size='sm'>
              ページ名（スラッシュ区切りで階層にします。例: 設計/API仕様）
            </Label>
            <Input
              id='wiki-new-title'
              blockSize='sm'
              required
              value={title}
              placeholder='例: 開発環境セットアップ'
              onChange={(event) => setTitle(event.target.value)}
            />
            <Label htmlFor='wiki-new-tags' size='sm'>
              タグ（カンマ区切り）
            </Label>
            <Input
              id='wiki-new-tags'
              blockSize='sm'
              value={tags}
              placeholder='例: 設計, インフラ'
              onChange={(event) => setTags(event.target.value)}
            />
            <div className='flex items-center justify-between gap-2'>
              <Label htmlFor='wiki-new-body' size='sm'>
                本文（Markdown）
              </Label>
              <DraftAssist
                kind='wiki'
                title={title}
                onResult={(result) => {
                  if (result.body) setBody(result.body);
                }}
              />
            </div>
            <textarea
              id='wiki-new-body'
              className={`${fieldClass} min-h-64 font-mono`}
              value={body}
              onChange={(event) => setBody(event.target.value)}
            />
            <div className='flex items-center justify-between'>
              <Button type='button' size='sm' variant='outline' onClick={() => setMode('view')}>
                キャンセル
              </Button>
              <Button type='submit' size='sm' variant='solid-fill' disabled={busy || !title.trim()}>
                保存する
              </Button>
            </div>
          </form>
        )}

        {mode !== 'new' && !selected && (
          <div className='rounded-8 border border-solid-gray-200 bg-white px-4 py-10 text-center text-dns-16N-130 text-solid-gray-600'>
            {needle || activeTag
              ? '条件に一致するWikiページはありません。'
              : 'Wikiページがまだありません。「Wikiの追加」から作成してください。'}
          </div>
        )}

        {mode === 'edit' && selected && (
          <form
            className='flex flex-col gap-3 rounded-8 border border-solid-gray-200 bg-white p-4'
            onSubmit={(event) => {
              event.preventDefault();
              void saveEdit();
            }}
          >
            <h3 className='m-0 text-std-16B-170'>Wiki編集: {selected.title}</h3>
            <Label htmlFor='wiki-edit-title' size='sm'>
              ページ名
            </Label>
            <Input
              id='wiki-edit-title'
              blockSize='sm'
              required
              value={title}
              onChange={(event) => setTitle(event.target.value)}
            />
            <Label htmlFor='wiki-edit-tags' size='sm'>
              タグ（カンマ区切り）
            </Label>
            <Input
              id='wiki-edit-tags'
              blockSize='sm'
              value={tags}
              onChange={(event) => setTags(event.target.value)}
            />
            <div className='flex items-center justify-between gap-2'>
              <Label htmlFor='wiki-edit-body' size='sm'>
                本文（Markdown）
              </Label>
              <DraftAssist
                kind='wiki'
                title={title}
                body={body}
                onResult={(result) => {
                  if (result.body) setBody(result.body);
                }}
              />
            </div>
            <textarea
              id='wiki-edit-body'
              className={`${fieldClass} min-h-64 font-mono`}
              value={body}
              onChange={(event) => setBody(event.target.value)}
            />
            <div className='flex items-center justify-between'>
              <Button type='button' size='sm' variant='outline' onClick={() => setMode('view')}>
                キャンセル
              </Button>
              <Button type='submit' size='sm' variant='solid-fill' disabled={busy || !title.trim()}>
                保存する
              </Button>
            </div>
          </form>
        )}

        {mode === 'view' && selected && (
          <article className='rounded-8 border border-solid-gray-200 bg-white'>
            <header className='flex flex-wrap items-center justify-between gap-2 border-b border-solid-gray-200 px-4 py-3'>
              <h3 className='m-0 text-std-18B-160 text-solid-gray-900'>{selected.title}</h3>
              {canEdit && (
                <div className='flex gap-2'>
                  <Button type='button' size='sm' variant='outline' onClick={() => setMode('edit')}>
                    編集
                  </Button>
                  <Button
                    type='button'
                    size='sm'
                    variant='outline'
                    disabled={busy}
                    onClick={() => {
                      if (window.confirm(`「${selected.title}」を削除しますか？`)) {
                        void onDelete(selected).then(() => setSelectedId(null));
                      }
                    }}
                  >
                    削除
                  </Button>
                </div>
              )}
            </header>
            <div className='flex flex-col gap-3 px-5 py-4'>
              {(selected.tags ?? []).length > 0 && (
                <div className='flex flex-wrap gap-2'>
                  {(selected.tags ?? []).map((tag) => (
                    <button key={tag} type='button' className={chipClass(activeTag === tag)} onClick={() => setActiveTag(tag)}>
                      #{tag}
                    </button>
                  ))}
                </div>
              )}
              {selected.body ? (
                <ExAppUsageMarkdownRenderer content={selected.body} size='sm' />
              ) : (
                <p className='m-0 text-dns-16N-130 text-solid-gray-600'>本文はまだありません。</p>
              )}
              <p className='m-0 border-t border-solid-gray-200 pt-3 text-dns-14N-130 text-solid-gray-600'>
                最終更新: {selected.updatedBy}（{selected.updatedAt.slice(0, 16).replace('T', ' ')}）
              </p>
            </div>
          </article>
        )}
      </div>

      <aside className='flex flex-col gap-4'>
        <section className='flex flex-col gap-2'>
          <h2 className='m-0 text-dns-14B-130 text-solid-gray-900'>Wiki検索</h2>
          <form
            className='flex gap-2 rounded-8 border border-solid-gray-200 bg-white p-3'
            onSubmit={(event) => event.preventDefault()}
          >
            <Input
              aria-label='Wiki検索'
              blockSize='sm'
              className='min-w-0 flex-1'
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <Button type='submit' size='sm' variant='outline'>
              検索
            </Button>
          </form>
        </section>

        <section className='flex flex-col gap-2'>
          <button
            type='button'
            className='m-0 text-left text-dns-14B-130 text-solid-gray-900'
            onClick={() => setTagsOpen((open) => !open)}
          >
            {tagsOpen ? '⌃' : '⌄'} タグ一覧（{tagCounts.length}）
          </button>
          {tagsOpen && (
            <div className='rounded-8 border border-solid-gray-200 bg-white p-3'>
              {tagCounts.length === 0 && (
                <p className='m-0 text-dns-14N-130 text-solid-gray-600'>タグがまだつけられていません。</p>
              )}
              {tagCounts.length > 0 && (
                <div className='flex flex-wrap gap-2'>
                  {activeTag && (
                    <button type='button' className={chipClass(false)} onClick={() => setActiveTag('')}>
                      すべて
                    </button>
                  )}
                  {tagCounts.map(([tag, count]) => (
                    <button
                      key={tag}
                      type='button'
                      className={chipClass(activeTag === tag)}
                      onClick={() => setActiveTag(tag)}
                    >
                      {tag}（{count}）
                    </button>
                  ))}
                </div>
              )}
            </div>
          )}
        </section>

        <section className='flex flex-col gap-2'>
          <button
            type='button'
            className='m-0 text-left text-dns-14B-130 text-solid-gray-900'
            onClick={() => setPagesOpen((open) => !open)}
          >
            {pagesOpen ? '⌃' : '⌄'} ページ一覧（{listed.length}）
          </button>
          {pagesOpen && (
            <div className='rounded-8 border border-solid-gray-200 bg-white p-2'>
              {listed.length === 0 && (
                <p className='m-0 px-2 py-1 text-dns-14N-130 text-solid-gray-600'>ページはありません。</p>
              )}
              {listed.map((page) => (
                <button
                  key={page.id}
                  type='button'
                  className={`block w-full truncate rounded-4 py-1 text-left text-dns-14N-130 text-blue-900 ${
                    mode === 'view' && selected?.id === page.id ? 'bg-solid-gray-100 font-bold' : 'hover:bg-blue-50'
                  }`}
                  style={{ paddingLeft: `${12 + depth(page) * 14}px` }}
                  onClick={() => {
                    setSelectedId(page.id);
                    setMode('view');
                  }}
                >
                  {page.title}
                </button>
              ))}
            </div>
          )}
        </section>
      </aside>
    </div>
  );
};
