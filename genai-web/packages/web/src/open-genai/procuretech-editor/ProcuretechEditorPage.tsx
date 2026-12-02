import MDEditor from '@uiw/react-md-editor';
import type { ExecuteState, ICommand, TextAreaTextApi } from '@uiw/react-md-editor/commands';
import * as commands from '@uiw/react-md-editor/commands';
import '@uiw/react-md-editor/markdown-editor.css';
import type { PredictRequest } from 'genai-web';
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  PiArrowDown,
  PiArrowUp,
  PiBookOpenBold,
  PiColumns,
  PiCopySimple,
  PiDownloadSimple,
  PiEye,
  PiFilePlus,
  PiFileText,
  PiFloppyDisk,
  PiFolderOpen,
  PiFolders,
  PiImage,
  PiMagicWand,
  PiPencilSimple,
  PiPlus,
  PiTable,
  PiTrash,
  PiTreeStructure,
  PiUploadSimple,
} from 'react-icons/pi';
import { Link, useNavigate, useSearchParams } from 'react-router';
import { Markdown } from '@/components/Markdown';
import { PageTitle } from '@/components/PageTitle';
import {
  CustomDialog,
  CustomDialogBody,
  CustomDialogHeader,
  CustomDialogPanel,
} from '@/components/ui/CustomDialog';
import { Button } from '@/components/ui/dads/Button';
import { Input } from '@/components/ui/dads/Input';
import { ProgressIndicator } from '@/components/ui/dads/ProgressIndicator';
import { LoadingButton } from '@/components/ui/LoadingButton';
import { ExAppUsageMarkdownRenderer } from '@/features/exapp/components/ExAppUsageMarkdownRenderer';
import { ManagedAppHeader } from '@/features/exapp/components/ManagedAppHeader';
import { MermaidRenderer } from '@/features/exapp/components/MermaidRenderer';
import { useDownloadArtifactCarrier } from '@/features/exapp/hooks/useDownloadArtifactCarrier';
import { useFetchExApp } from '@/features/exapp/hooks/useFetchExApp';
import { mermaidToPngDataUrl } from '@/features/exapp/utils/mermaid';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { MERMAID_DIAGRAM_TYPES } from '@/features/generate-diagram/constants';
import type { MermaidDiagramType } from '@/features/generate-diagram/types';
import {
  extractDiagramCode,
  normalizeDiagramCode,
} from '@/features/generate-diagram/utils/extractDiagram';
import { LayoutBody } from '@/layout/LayoutBody';
import { PROCURETECH_EDITOR_EXAPP_ID } from '@/layout/navItems';
import { useOfficeAvailable } from '@/open-genai/optional-app-health/useOptionalAppAvailable';
import { stageOfficeFile } from '@/open-genai/office/handoff';
import { officeAppIdForPath, officePathForFormat } from '@/open-genai/office/kinds';
import { clearSavedCompose, readSavedCompose, writeSavedCompose } from '@/open-genai/procuretech-editor/composeView';
import { predict } from '@/lib/chatApi';
import { teamApi } from '@/lib/fetcher';
import { findModelByModelId, resolveSelectedModelId } from '@/models';
import { getPrompter } from '@/prompts';
import { isUseCaseEnabled } from '@/utils/isUseCaseEnabled';
import {
  baseName,
  composeFormatOf,
  EDITOR_COMPOSE_FORMATS,
  extractImageSources,
  fileToBase64,
  formatBytes,
  isVisualComposeFormat,
  markdownImage,
  resolveProjectImagePath,
  rewriteImageSources,
  triggerDownload,
} from './format';
import { bindEditorImeTabGuard } from './imeTab';
import type {
  EditorComposeFile,
  EditorComposeFormat,
  EditorComposeResult,
  EditorComposition,
  EditorCompositionItem,
  EditorCompositionOutput,
  EditorFile,
  EditorFileKind,
  EditorGenerateTheme,
} from './types';
import {
  fetchCompose,
  fetchFileContent,
  fetchGeneration,
  fetchGenerationWaitingBlob,
  fetchProjectWaitingBlob,
  postComposeMermaid,
  useEditorActions,
  useEditorComposition,
  useEditorConfig,
  useEditorProject,
  useEditorProjects,
} from './useProcuretechEditor';
import { WaitingPicturePanel } from './WaitingPicturePanel';
import './procuretechEditor.css';

type TreeNode = {
  name: string;
  path: string;
  type: 'dir' | 'file';
  kind?: EditorFileKind;
  size?: number;
  children: TreeNode[];
};

const TEXT_KINDS: ReadonlySet<EditorFileKind> = new Set(['markdown', 'text']);

const buildTree = (files: EditorFile[]): TreeNode[] => {
  const root: TreeNode = { name: '', path: '', type: 'dir', children: [] };
  for (const f of files) {
    const segments = f.rel_path.split('/');
    let cursor = root;
    segments.forEach((seg, idx) => {
      const isLeaf = idx === segments.length - 1;
      // `.keep` は空フォルダ保持用センチネル。ファイルとしては表示しない。
      if (isLeaf && seg === '.keep') return;
      const path = segments.slice(0, idx + 1).join('/');
      let child = cursor.children.find((c) => c.name === seg);
      if (!child) {
        child = {
          name: seg,
          path,
          type: isLeaf ? 'file' : 'dir',
          kind: isLeaf ? f.kind : undefined,
          size: isLeaf ? f.size : undefined,
          children: [],
        };
        cursor.children.push(child);
      }
      cursor = child;
    });
  }
  const sort = (node: TreeNode) => {
    node.children.sort((a, b) => {
      if (a.type !== b.type) return a.type === 'dir' ? -1 : 1;
      return a.name.localeCompare(b.name, 'ja');
    });
    node.children.forEach(sort);
  };
  sort(root);
  return root.children;
};

const FileIcon = ({ kind }: { kind?: EditorFileKind }) => {
  if (kind === 'excel') return <PiTable className='size-4 shrink-0 text-green-700' />;
  if (kind === 'image') return <PiImage className='size-4 shrink-0 text-purple-700' />;
  return <PiFileText className='size-4 shrink-0 text-solid-gray-600' />;
};

// ツールバーのカスタムコマンド（表挿入・AI校正プレースホルダ）。
const insertTable: ICommand = {
  name: 'insert-table',
  keyCommand: 'insert-table',
  buttonProps: { 'aria-label': '表を挿入', title: '表を挿入' },
  icon: <PiTable style={{ width: 16, height: 16 }} />,
  execute: (_state, api) => {
    api.replaceSelection('\n| 見出し1 | 見出し2 |\n| --- | --- |\n| 値1 | 値2 |\n');
  },
};

// AI 文書校正（編集アシスト）で選べる操作。テーマ非依存の汎用機能。
type AiEditAction = 'expand' | 'summarize' | 'format' | 'rewrite';
const AI_EDIT_ACTIONS: {
  value: AiEditAction;
  label: string;
  instruction: string;
}[] = [
  {
    value: 'rewrite',
    label: 'リライト',
    instruction: '次の文章を、意味を保ちつつ、より明確で読みやすい表現に書き直してください。',
  },
  {
    value: 'expand',
    label: '加筆',
    instruction: '次の文章を、意味を変えずに具体例や補足説明を加えて自然に加筆してください。',
  },
  {
    value: 'summarize',
    label: '要約',
    instruction: '次の文章の要点を保ちながら、簡潔に要約してください。',
  },
  {
    value: 'format',
    label: '整形',
    instruction:
      '次の文章を、内容を変えずに表現・体裁（見出し・箇条書き・句読点・表記ゆれ）を整えてください。',
  },
];

// AI 応答が丸ごとコードフェンスで囲まれている場合に中身だけを取り出す。
const stripCodeFence = (s: string): string => {
  const m = s.trim().match(/^```[^\n]*\n([\s\S]*?)\n```$/);
  return m ? m[1] : s.trim();
};

// 見出しは H1〜H6 を選べるドロップダウン（参考実装のプルダウン相当）。
const headingGroup: ICommand = commands.group(
  [
    commands.title1,
    commands.title2,
    commands.title3,
    commands.title4,
    commands.title5,
    commands.title6,
  ],
  {
    name: 'title',
    groupName: 'title',
    buttonProps: { 'aria-label': '見出し (H1〜H6)', title: '見出し (H1〜H6)' },
  },
);

// AI 図生成で選べるタイプ（AI 自動 + Mermaid 各種）。
const DIAGRAM_TYPE_OPTIONS: { value: 'AI' | MermaidDiagramType; label: string }[] = [
  { value: 'AI', label: 'AI におまかせ（自動判定）' },
  ...(Object.entries(MERMAID_DIAGRAM_TYPES) as [MermaidDiagramType, string][]).map(
    ([value, label]) => ({ value, label }),
  ),
];

// 図生成モーダルで見せる作業手順。画像化は書き出し時に行う。
type DiagramStep = 'prompt' | 'mermaid';
const DIAGRAM_PIPELINE: {
  id: DiagramStep;
  active: string;
  done: string;
  pending: string;
}[] = [
  {
    id: 'prompt',
    active: 'プロンプトを作成しています',
    done: 'プロンプトを作成しました',
    pending: 'プロンプトを作成します',
  },
  {
    id: 'mermaid',
    active: 'Mermaid図を作成しています',
    done: 'Mermaid図を作成しました',
    pending: 'Mermaid図を作成します',
  },
];

const resolveMermaidType = (raw: string): MermaidDiagramType => {
  const cand = (raw.match(/<output>(.*?)<\/output>/i)?.[1] ?? '').toLowerCase().trim();
  const keys = Object.keys(MERMAID_DIAGRAM_TYPES) as MermaidDiagramType[];
  return keys.find((k) => k === cand || cand.includes(k) || k.includes(cand)) ?? 'flowchart';
};

const DiagramPipeline = ({ step }: { step: DiagramStep | 'ready' }) => {
  const index =
    step === 'ready'
      ? DIAGRAM_PIPELINE.length
      : DIAGRAM_PIPELINE.findIndex((item) => item.id === step);
  return (
    <ol className='flex flex-col gap-2' aria-live='polite'>
      {DIAGRAM_PIPELINE.map((item, i) => {
        const done = i < index;
        const active = i === index;
        return (
          <li
            key={item.id}
            className={`flex min-h-10 items-center rounded-6 px-3 py-2 ${
              done
                ? 'bg-blue-50 text-solid-gray-800'
                : active
                  ? 'bg-solid-gray-50 text-solid-gray-800'
                  : 'border border-solid-gray-200 text-solid-gray-500'
            }`}
          >
            {active ? (
              <ProgressIndicator label={item.active} />
            ) : (
              <span>{done ? item.done : item.pending}</span>
            )}
          </li>
        );
      })}
    </ol>
  );
};

type ViewMode = 'split' | 'edit' | 'preview';

// プレビューの見出し・表スタイル（プレビュー表示専用。保存内容には影響しない）。
// spec-app の Word 出力（custom-reference.docx）の見た目に寄せた「調達仕様書風」を含む。
type PreviewStyle = 'plain' | 'spec' | 'numbered';
const PREVIEW_STYLE_OPTIONS: { value: PreviewStyle; label: string }[] = [
  { value: 'plain', label: 'プレーン' },
  { value: 'spec', label: '調達仕様書風（第N章）' },
  { value: 'numbered', label: '番号付き（1 / 1.1）' },
];
const PREVIEW_STYLE_STORAGE_KEY = 'procuretech-editor:previewStyle';
const previewStyleClass = (style: PreviewStyle): string =>
  style === 'spec'
    ? 'pte-preview pte-preview--spec'
    : style === 'numbered'
      ? 'pte-preview pte-preview--numbered'
      : '';

const PROJECTS_TAB = 'projects';
const EDIT_TAB = 'edit';
const EXPORT_TAB = 'export';
const EDITOR_TABS = [PROJECTS_TAB, EDIT_TAB, EXPORT_TAB];
const EDITOR_VIEW_KEY = 'procuretech-editor-last-view';

const readEditorView = (): { projectId: string | null; activeTab: string; selectedPath: string | null } => {
  try {
    const raw = sessionStorage.getItem(EDITOR_VIEW_KEY);
    if (!raw) return { projectId: null, activeTab: PROJECTS_TAB, selectedPath: null };
    const parsed = JSON.parse(raw) as {
      projectId?: unknown;
      activeTab?: unknown;
      selectedPath?: unknown;
    };
    const activeTab = EDITOR_TABS.includes(String(parsed.activeTab))
      ? String(parsed.activeTab)
      : PROJECTS_TAB;
    const projectId = typeof parsed.projectId === 'string' && parsed.projectId ? parsed.projectId : null;
    const selectedPath =
      typeof parsed.selectedPath === 'string' && parsed.selectedPath ? parsed.selectedPath : null;
    if (activeTab === PROJECTS_TAB || !projectId) {
      return { projectId: null, activeTab: PROJECTS_TAB, selectedPath: null };
    }
    return { projectId, activeTab, selectedPath };
  } catch {
    return { projectId: null, activeTab: PROJECTS_TAB, selectedPath: null };
  }
};

const FileManagerModal = ({
  open,
  onClose,
  tree,
  selectedPath,
  busy,
  onOpen,
  onNew,
  onUpload,
  onRename,
  onDuplicate,
  onDelete,
}: {
  open: boolean;
  onClose: () => void;
  tree: TreeNode[];
  selectedPath: string | null;
  busy: boolean;
  onOpen: (path: string) => void;
  onNew: () => void;
  onUpload: (files: FileList | null) => void;
  onRename: (path: string) => void;
  onDuplicate: (path: string) => void;
  onDelete: (path: string) => void;
}) => {
  const uploadRef = useRef<HTMLInputElement>(null);

  const renderNodes = (nodes: TreeNode[], depth: number): ReactNode =>
    nodes.map((node) =>
      node.type === 'dir' ? (
        <li key={node.path}>
          <div
            className='flex items-center gap-1.5 py-1 text-dns-14N-130 text-solid-gray-700'
            style={{ paddingLeft: `${depth * 16}px` }}
          >
            <PiFolderOpen className='size-4 shrink-0 text-amber-600' />
            <span className='truncate'>{node.name}</span>
          </div>
          <ul>{renderNodes(node.children, depth + 1)}</ul>
        </li>
      ) : (
        <li key={node.path}>
          <div
            className={
              node.path === selectedPath
                ? 'flex items-center gap-2 rounded-4 bg-blue-50 px-2 py-1.5'
                : 'flex items-center gap-2 rounded-4 px-2 py-1.5 hover:bg-solid-gray-50'
            }
            style={{ paddingLeft: `${depth * 16 + 8}px` }}
          >
            <button
              type='button'
              onClick={() => onOpen(node.path)}
              className='flex min-w-0 flex-1 items-center gap-1.5 text-left'
            >
              <FileIcon kind={node.kind} />
              <span className='truncate text-std-14N-160 text-solid-gray-900'>{node.name}</span>
              {typeof node.size === 'number' && (
                <span className='shrink-0 text-dns-14N-130 text-solid-gray-500'>
                  {formatBytes(node.size)}
                </span>
              )}
            </button>
            <button
              type='button'
              disabled={busy}
              onClick={() => onRename(node.path)}
              title='リネーム'
              className='rounded-4 p-1 text-solid-gray-600 hover:bg-white disabled:opacity-50'
            >
              <PiPencilSimple className='size-4' />
            </button>
            <button
              type='button'
              disabled={busy}
              onClick={() => onDuplicate(node.path)}
              title='複製'
              className='rounded-4 p-1 text-solid-gray-600 hover:bg-white disabled:opacity-50'
            >
              <PiCopySimple className='size-4' />
            </button>
            <button
              type='button'
              disabled={busy}
              onClick={() => onDelete(node.path)}
              title='削除'
              className='rounded-4 p-1 text-error-1 hover:bg-white disabled:opacity-50'
            >
              <PiTrash className='size-4' />
            </button>
          </div>
        </li>
      ),
    );

  return (
    <CustomDialog isOpen={open} onClose={onClose}>
      <CustomDialogPanel className='max-w-xl'>
        <CustomDialogHeader hasClose onClose={onClose}>
          <span className='inline-flex items-center gap-2'>
            <PiFolders className='size-6 text-solid-gray-700' />
            フォルダ・ファイル管理
          </span>
        </CustomDialogHeader>
        <CustomDialogBody>
          <div className='mb-3 flex flex-wrap items-center gap-2'>
            <Button type='button' variant='outline' size='sm' disabled={busy} onClick={onNew}>
              <span className='inline-flex items-center gap-1'>
                <PiFilePlus className='size-4' />
                新規 Markdown
              </span>
            </Button>
            <Button
              type='button'
              variant='outline'
              size='sm'
              disabled={busy}
              onClick={() => uploadRef.current?.click()}
            >
              <span className='inline-flex items-center gap-1'>
                <PiUploadSimple className='size-4' />
                アップロード
              </span>
            </Button>
            <input
              ref={uploadRef}
              type='file'
              multiple
              className='sr-only'
              onChange={(e) => {
                onUpload(e.target.files);
                if (uploadRef.current) uploadRef.current.value = '';
              }}
            />
          </div>
          <div className='max-h-[60vh] overflow-auto rounded-8 border border-solid-gray-300 p-2'>
            {tree.length === 0 ? (
              <p className='px-2 py-6 text-center text-dns-14N-130 text-solid-gray-500'>
                ファイルがありません。「新規 Markdown」またはアップロードで追加してください。
              </p>
            ) : (
              <ul className='flex flex-col'>{renderNodes(tree, 0)}</ul>
            )}
          </div>
          <p className='mt-3 text-dns-14N-130 text-solid-gray-600'>
            ファイル名をクリックするとエディタで開きます。リネーム・複製・削除はここで行います。
            画像はここからは追加できません。エディタの画像ボタンから挿入すると images
            フォルダに保存されます。
          </p>
        </CustomDialogBody>
      </CustomDialogPanel>
    </CustomDialog>
  );
};

type ComposeUiState =
  | { phase: 'idle' }
  | {
      phase: 'running';
      requestId?: string;
      progress?: number;
      currentStep?: string;
    }
  | {
      phase: 'done';
      pack?: 'zip' | 'files';
      files?: EditorComposeFile[];
      url?: string;
      objectKey?: string;
      delivery?: 'open' | 'carrier';
      filename?: string;
      names?: string[];
      skipped?: { name: string; reason: string }[];
    }
  | { phase: 'error'; message: string };

const composeStatus = (res: EditorComposeResult): string => String(res.status ?? '').toLowerCase();

const composeFileLabel = (format: string): string => {
  if (format === 'docx') return '文書で開く';
  if (format === 'xlsx') return '表計算で開く';
  if (format === 'pptx') return 'スライドで開く';
  if (format === 'html') return 'ブラウザで開く';
  return 'ダウンロード';
};

/** 合成 API の応答を待ち画面 / 完了 / エラーへ写す。 */
const composeUiFromResult = (res: EditorComposeResult, requestId?: string): ComposeUiState => {
  if (composeStatus(res) === 'error' || res.error) {
    return { phase: 'error', message: res.error || '書き出しに失敗しました。' };
  }
  if (composeStatus(res) === 'success' && res.pack === 'files') {
    if (!res.files?.length) {
      return { phase: 'error', message: '個別に開けるファイルがありませんでした。' };
    }
    return {
      phase: 'done',
      pack: 'files',
      files: res.files,
      names: res.outputs,
      skipped: res.skipped,
    };
  }
  if (composeStatus(res) === 'success' || res.download_url || res.object_key) {
    return {
      phase: 'done',
      url: res.download_url || undefined,
      objectKey: res.object_key,
      delivery: res.delivery,
      filename: res.download_filename,
      names: res.outputs,
      skipped: res.skipped,
    };
  }
  if (res.request_id || requestId) {
    return {
      phase: 'running',
      requestId: res.request_id || requestId,
      progress: res.progress,
      currentStep: res.current_step,
    };
  }
  return { phase: 'error', message: '書き出しを開始できませんでした。もう一度お試しください。' };
};

// 出力ファイルの合成定義エディタ（書き出し・統合タブ）。
// テーマ既定を初期表示し、プロジェクト単位で並べ替え・ON/OFF・出力追加を上書きできる。
const CompositionEditor = ({ projectId }: { projectId: string }) => {
  const { data, isLoading, mutate } = useEditorComposition(projectId);
  const actions = useEditorActions();
  const officeAvailable = useOfficeAvailable();
  const navigate = useNavigate();
  const { downloadCarrier } = useDownloadArtifactCarrier();
  const [outputs, setOutputs] = useState<EditorCompositionOutput[]>([]);
  const [dirty, setDirty] = useState(false);
  const [newOutputName, setNewOutputName] = useState('');
  const [newOutputFormat, setNewOutputFormat] = useState<EditorComposeFormat>('docx');
  const [savedNotice, setSavedNotice] = useState(false);
  const [carrierLoading, setCarrierLoading] = useState(false);
  const [openingKey, setOpeningKey] = useState<string | null>(null);
  const [openError, setOpenError] = useState<string | null>(null);
  const [compose, setCompose] = useState<ComposeUiState>(() => {
    const saved = readSavedCompose(projectId);
    return saved
      ? { phase: 'done', pack: 'files', files: saved.files, names: saved.names, skipped: saved.skipped }
      : { phase: 'idle' };
  });
  const [composeWaitingSrc, setComposeWaitingSrc] = useState<string | null>(null);
  const composeWaitingRef = useRef<string | null>(null);

  const setComposeWaitingUrl = useCallback((url: string | null) => {
    if (composeWaitingRef.current) URL.revokeObjectURL(composeWaitingRef.current);
    composeWaitingRef.current = url;
    setComposeWaitingSrc(url);
  }, []);

  useEffect(
    () => () => {
      if (composeWaitingRef.current) URL.revokeObjectURL(composeWaitingRef.current);
    },
    [],
  );

  useEffect(() => {
    if (compose.phase === 'done' && compose.pack === 'files' && compose.files?.length) {
      writeSavedCompose({
        projectId,
        files: compose.files,
        names: compose.names,
        skipped: compose.skipped,
      });
    }
  }, [compose, projectId]);

  const composeRequestId = compose.phase === 'running' ? compose.requestId : null;
  const mermaidPostedRef = useRef('');
  useEffect(() => {
    if (!composeRequestId) return;
    let stop = false;
    const apply = (res: Awaited<ReturnType<typeof fetchCompose>>) => {
      setCompose(composeUiFromResult(res, composeRequestId));
      const items = res.mermaid ?? [];
      if (!items.length || mermaidPostedRef.current === composeRequestId) return;
      mermaidPostedRef.current = composeRequestId;
      void (async () => {
        const assets: Record<string, string> = {};
        for (const item of items) {
          if (!item?.path || !item?.code) continue;
          try {
            const dataUrl = await mermaidToPngDataUrl(item.code, 2, { landscape: true });
            const comma = dataUrl.indexOf(',');
            assets[item.path] = comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl;
          } catch {
            // 1件失敗しても他を続ける。全部失敗なら次のポーリングで再試行する。
          }
        }
        if (!Object.keys(assets).length) {
          mermaidPostedRef.current = '';
          return;
        }
        try {
          await postComposeMermaid(projectId, composeRequestId, assets);
        } catch {
          mermaidPostedRef.current = '';
        }
      })();
    };
    const poll = async () => {
      if (stop) return;
      try {
        apply(await fetchCompose(projectId, composeRequestId));
      } catch {
        setCompose({ phase: 'error', message: '合成状況の取得に失敗しました。' });
      }
    };
    void poll();
    const timer = window.setInterval(poll, 1500);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [composeRequestId, projectId]);

  // サーバから取得した定義でローカル状態を初期化（プロジェクト/取得結果が変わったとき）。
  const loadedKey = data ? `${projectId}:${data.saved}:${data.composition.outputs.length}` : null;
  const initRef = useRef<string | null>(null);
  useEffect(() => {
    if (!data || !loadedKey) return;
    if (initRef.current === loadedKey) return;
    initRef.current = loadedKey;
    setOutputs(data.composition.outputs.map((o) => ({ ...o, items: [...o.items] })));
    setDirty(false);
  }, [data, loadedKey]);

  const theme = data?.theme;
  const files = useMemo(() => data?.files ?? [], [data]);
  const sectionLabel = useMemo(() => {
    const m: Record<string, string> = {};
    for (const s of theme?.sections ?? []) m[s.key] = s.label;
    return m;
  }, [theme]);
  const fileByKey = useMemo(() => {
    const m: Record<string, (typeof files)[number]> = {};
    for (const f of files) if (f.section_key) m[f.section_key] ??= f;
    return m;
  }, [files]);
  const fileById = useMemo(() => {
    const m: Record<string, (typeof files)[number]> = {};
    for (const f of files) m[f.id] = f;
    return m;
  }, [files]);

  // ある合成項目の表示情報（ラベル・実ファイル有無）を解決する。
  const resolveItem = useCallback(
    (item: EditorCompositionItem) => {
      if (item.section_key) {
        const f = fileByKey[item.section_key];
        return {
          label: sectionLabel[item.section_key] ?? f?.rel_path ?? item.section_key,
          path: f?.rel_path,
          available: !!f,
        };
      }
      if (item.file_id) {
        const f = fileById[item.file_id];
        return { label: f?.rel_path ?? '(不明なファイル)', path: f?.rel_path, available: !!f };
      }
      return { label: '(不明)', path: undefined, available: false };
    },
    [fileByKey, fileById, sectionLabel],
  );

  // Excel 出力に紐づく section key（Markdown の「章を追加」候補からは除外する）。
  const excelSectionKeys = useMemo(() => {
    const s = new Set<string>();
    for (const o of theme?.outputs ?? []) {
      if (o.kind === 'excel') for (const k of o.sections) s.add(k);
    }
    return s;
  }, [theme]);

  // 追加候補（章＝生成 section / その他＝手動の md・text ファイル）。
  const composable = useMemo(
    () => files.filter((f) => f.kind === 'markdown' || f.kind === 'text'),
    [files],
  );
  const sectionOptions = useMemo(() => {
    const fromTheme = (theme?.sections ?? []).filter(
      (s) => !!fileByKey[s.key] && !excelSectionKeys.has(s.key),
    );
    const known = new Set(fromTheme.map((s) => s.key));
    const extras = composable
      .filter(
        (f) => !!f.section_key && !known.has(f.section_key) && !excelSectionKeys.has(f.section_key),
      )
      .map((f) => ({ key: f.section_key as string, label: f.rel_path }));
    return [...fromTheme, ...extras];
  }, [theme, fileByKey, excelSectionKeys, composable]);
  const fileOptions = useMemo(() => composable.filter((f) => !f.section_key), [composable]);

  const update = useCallback((next: EditorCompositionOutput[]) => {
    setOutputs(next);
    setDirty(true);
  }, []);

  const patchOutput = useCallback(
    (idx: number, patch: Partial<EditorCompositionOutput>) => {
      update(outputs.map((o, i) => (i === idx ? { ...o, ...patch } : o)));
    },
    [outputs, update],
  );

  const moveItem = useCallback(
    (oi: number, ii: number, dir: -1 | 1) => {
      const items = [...outputs[oi].items];
      const j = ii + dir;
      if (j < 0 || j >= items.length) return;
      [items[ii], items[j]] = [items[j], items[ii]];
      patchOutput(oi, { items });
    },
    [outputs, patchOutput],
  );

  const removeItem = useCallback(
    (oi: number, ii: number) => {
      patchOutput(oi, { items: outputs[oi].items.filter((_, i) => i !== ii) });
    },
    [outputs, patchOutput],
  );

  const addItem = useCallback(
    (oi: number, value: string) => {
      if (!value) return;
      const [kind, key] = value.split(':', 2);
      const item: EditorCompositionItem = kind === 'sec' ? { section_key: key } : { file_id: key };
      patchOutput(oi, { items: [...outputs[oi].items, item] });
    },
    [outputs, patchOutput],
  );

  const addOutput = useCallback(() => {
    const name = newOutputName.trim();
    if (!name) return;
    update([
      ...outputs,
      { id: `output-${Date.now()}`, name, format: newOutputFormat, enabled: true, items: [] },
    ]);
    setNewOutputName('');
  }, [newOutputFormat, newOutputName, outputs, update]);

  const removeOutput = useCallback(
    (oi: number) => update(outputs.filter((_, i) => i !== oi)),
    [outputs, update],
  );

  const currentComposition = useCallback(
    (): EditorComposition => ({ theme: data?.composition.theme ?? theme?.id ?? '', outputs }),
    [data, theme, outputs],
  );

  const onSave = useCallback(async () => {
    const res = await actions.saveComposition(projectId, currentComposition());
    if (res) {
      setDirty(false);
      setSavedNotice(true);
      window.setTimeout(() => setSavedNotice(false), 2000);
      await mutate();
    }
  }, [actions, projectId, currentComposition, mutate]);

  // 原稿の ```mermaid を 1 回だけ PNG 化し、画像参照へ差し替える（docx / html / pptx 共通）。
  // PPTX でノートが新たに図にした枚は、合成中の handshake だけが PNG 化する。
  const materializeMermaid = useCallback(async (): Promise<Record<string, string>> => {
    const overrides: Record<string, string> = {};
    // 有効な Markdown 出力が参照するファイル（重複なし）を集める。
    const targets = new Map<string, string>(); // file id -> rel_path
    for (const o of outputs) {
      if (o.enabled === false || o.kind === 'excel') continue;
      if (!isVisualComposeFormat(composeFormatOf(o))) continue;
      for (const it of o.items) {
        const f = it.section_key
          ? fileByKey[it.section_key]
          : it.file_id
            ? fileById[it.file_id]
            : undefined;
        if (f && f.kind === 'markdown') targets.set(f.id, f.rel_path);
      }
    }
    const landscape = outputs.some((o) => o.enabled !== false && composeFormatOf(o) === 'pptx');
    const fence = /```mermaid[^\n]*\n([\s\S]*?)```/g;
    for (const [fileId, relPath] of targets) {
      const content = (await fetchFileContent(projectId, relPath))?.content ?? '';
      if (!/```mermaid/.test(content)) continue;
      const blocks: string[] = [];
      let m: RegExpExecArray | null;
      fence.lastIndex = 0;
      // biome-ignore lint/suspicious/noAssignInExpressions: 正規表現の逐次マッチ
      while ((m = fence.exec(content)) !== null) blocks.push(m[1]);
      if (blocks.length === 0) continue;

      // ブロックを順に画像化してアップロードし、参照 rel_path を得る。
      const replacements: string[] = [];
      for (let i = 0; i < blocks.length; i++) {
        try {
          const dataUrl = await mermaidToPngDataUrl(blocks[i], 2, { landscape });
          const filename = `mermaid-${fileId}-${i}.png`;
          const uploaded = await actions.uploadFile(projectId, {
            filename,
            content_b64: dataUrl,
            dir: 'images',
          });
          replacements.push(uploaded ? `![diagram](${uploaded.rel_path})` : '');
        } catch {
          replacements.push(''); // 失敗時はそのブロックを空に（元コードは残さない）
        }
      }
      let idx = 0;
      fence.lastIndex = 0;
      const rewritten = content.replace(fence, (whole) => {
        const rep = replacements[idx++];
        return rep || whole; // 画像化に失敗した場合は元のブロックを残す
      });
      overrides[fileId] = rewritten;
    }
    return overrides;
  }, [outputs, fileByKey, fileById, projectId, actions]);

  const onCompose = useCallback(
    async (pack: 'zip' | 'files') => {
      clearSavedCompose();
      setCompose({ phase: 'running', progress: 0, currentStep: '図を画像化しています' });
      setOpenError(null);
      setComposeWaitingUrl(null);
      void fetchProjectWaitingBlob(projectId)
        .then((blob) => {
          setComposeWaitingUrl(URL.createObjectURL(blob));
        })
        .catch(() => undefined);
      let overrides: Record<string, string> = {};
      try {
        overrides = await materializeMermaid();
      } catch {
        // 画像化に失敗しても合成自体は続行（Mermaid はコードのまま出力される）。
        overrides = {};
      }
      if (Object.keys(overrides).length > 0) {
        await mutate(); // 追加した画像ファイルを一覧へ反映
      }
      const res = await actions.composeProject(projectId, currentComposition(), overrides, pack);
      setCompose(
        composeUiFromResult(
          res ?? { error: '書き出しを開始できませんでした。もう一度お試しください。' },
        ),
      );
    },
    [actions, projectId, currentComposition, materializeMermaid, mutate, setComposeWaitingUrl],
  );

  const openComposeFile = useCallback(
    async (file: EditorComposeFile) => {
      setOpeningKey(file.object_key);
      setOpenError(null);
      const officePath = officePathForFormat(file.format);
      const htmlTab = file.format === 'html' ? window.open('about:blank', '_blank') : null;
      try {
        const { blob } = await teamApi.getBlob(
          `procuretech-editor/exports/content?objectKey=${encodeURIComponent(file.object_key)}`,
        );
        if (officePath) {
          await stageOfficeFile(
            file.name,
            new Uint8Array(await blob.arrayBuffer()),
            officeAppIdForPath(officePath) ?? undefined,
          );
          navigate(`${officePath}?local=1`);
          return;
        }
        const url = URL.createObjectURL(
          file.format === 'html' ? new Blob([blob], { type: 'text/html' }) : blob,
        );
        if (file.format === 'html') {
          if (htmlTab) htmlTab.location.href = url;
          else window.open(url, '_blank');
          return;
        }
        const link = document.createElement('a');
        link.href = url;
        link.download = file.name;
        link.click();
        URL.revokeObjectURL(url);
      } catch {
        htmlTab?.close();
        setOpenError(`${file.name} を開けませんでした。もう一度お試しください。`);
      } finally {
        setOpeningKey(null);
      }
    },
    [navigate],
  );

  if (isLoading && !data) {
    return (
      <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
        合成定義を読み込んでいます…
      </div>
    );
  }
  if (data?.error) {
    return (
      <div className='rounded-8 border border-amber-300 bg-amber-50 p-4 text-dns-14N-130 text-solid-gray-800'>
        {data.error}
      </div>
    );
  }

  const composeConfigured = theme?.configured !== false;
  const enabledCount = outputs.filter((o) => o.enabled).length;

  return (
    <section className='flex flex-col gap-4'>
      <div className='rounded-8 border border-solid-gray-300 p-4'>
        <h2 className='text-std-18B-160 text-solid-gray-900'>文書の書き出し・合成</h2>
        <p className='mt-1 text-dns-14N-130 text-solid-gray-600'>
          出力ファイルに含めたい Markdown ファイルを順番に追加し、形式を選びます。
          {theme?.label ? `（テーマ: ${theme.label}）` : ''}
        </p>
        {!composeConfigured && (
          <p className='mt-2 rounded-8 border border-amber-300 bg-amber-50 px-3 py-2 text-dns-14N-130 text-solid-gray-800'>
            このテーマの合成 API が未設定です。管理者に設定を依頼してください。
          </p>
        )}

        <div className='mt-4 flex flex-col gap-4'>
          {outputs.map((out, oi) => {
            // Excel 出力（見積総括表・一次審査表）は「生成された単一ファイル」を出力するだけ。
            // 章の並べ替え UI は出さず、生成状況のみ表示する。
            if (out.kind === 'excel') {
              return (
                <div key={out.id} className='rounded-8 border border-solid-gray-300'>
                  <div className='flex items-center gap-2 border-b border-solid-gray-200 bg-solid-gray-50 px-3 py-2'>
                    <input
                      type='checkbox'
                      checked={out.enabled}
                      onChange={(e) => patchOutput(oi, { enabled: e.target.checked })}
                      className='size-4'
                      title='この出力ファイルを対象にする'
                    />
                    <input
                      type='text'
                      value={out.name}
                      onChange={(e) => patchOutput(oi, { name: e.target.value })}
                      className='min-w-0 flex-1 rounded-6 border border-solid-gray-300 px-2 py-1 text-std-16N-170'
                      placeholder='出力ファイル名'
                    />
                    <span className='shrink-0 text-dns-14N-130 text-solid-gray-500'>.xlsx</span>
                    <button
                      type='button'
                      onClick={() => removeOutput(oi)}
                      className='shrink-0 rounded-6 p-1 text-solid-gray-500 hover:bg-solid-gray-100 hover:text-error-1'
                      title='この出力ファイルを削除'
                    >
                      <PiTrash className='size-4' />
                    </button>
                  </div>
                  <div className='px-3 py-3 text-dns-14N-130 text-solid-gray-600'>
                    {out.builder === 'primaryexam' ? (
                      <span>
                        「書き出す」時に、その時点の各章（section2/4/5/6 相当）から
                        一次審査表を生成します。対象章が無い場合はスキップします。
                      </span>
                    ) : out.builder === 'quotation' ? (
                      <span>
                        「書き出す」時に、生成時の保存パラメータ（年度・フェーズ）から
                        見積総括表を生成します。
                      </span>
                    ) : (
                      <span>「書き出す」時に生成します。</span>
                    )}
                  </div>
                </div>
              );
            }
            return (
              <div key={out.id} className='rounded-8 border border-solid-gray-300'>
                <div className='flex items-center gap-2 border-b border-solid-gray-200 bg-solid-gray-50 px-3 py-2'>
                  <input
                    type='checkbox'
                    checked={out.enabled}
                    onChange={(e) => patchOutput(oi, { enabled: e.target.checked })}
                    className='size-4'
                    title='この出力ファイルを合成対象にする'
                  />
                  <input
                    type='text'
                    value={out.name}
                    onChange={(e) => patchOutput(oi, { name: e.target.value })}
                    className='min-w-0 flex-1 rounded-6 border border-solid-gray-300 px-2 py-1 text-std-16N-170'
                    placeholder='出力ファイル名'
                  />
                  <select
                    value={composeFormatOf(out)}
                    onChange={(e) =>
                      patchOutput(oi, { format: e.target.value as EditorComposeFormat })
                    }
                    className='shrink-0 rounded-6 border border-solid-gray-300 bg-white px-2 py-1 text-dns-14N-130 text-solid-gray-800'
                    title='出力形式'
                  >
                    {EDITOR_COMPOSE_FORMATS.map((fmt) => (
                      <option key={fmt} value={fmt}>
                        .{fmt}
                      </option>
                    ))}
                  </select>
                  <button
                    type='button'
                    onClick={() => removeOutput(oi)}
                    className='shrink-0 rounded-6 p-1 text-solid-gray-500 hover:bg-solid-gray-100 hover:text-error-1'
                    title='この出力ファイルを削除'
                  >
                    <PiTrash className='size-4' />
                  </button>
                </div>
                <div className='flex flex-col gap-1 p-3'>
                  {out.items.length === 0 && (
                    <p className='px-1 py-2 text-dns-14N-130 text-solid-gray-500'>
                      Markdownファイルが未設定です。下の「Markdownファイルを追加」から追加してください。
                    </p>
                  )}
                  {out.items.map((item, ii) => {
                    const info = resolveItem(item);
                    return (
                      <div
                        key={`${out.id}-${ii}-${item.section_key ?? item.file_id}`}
                        className='flex items-center gap-2 rounded-6 border border-solid-gray-200 px-2 py-1.5'
                      >
                        <span className='w-6 shrink-0 text-center text-dns-14N-130 text-solid-gray-400'>
                          {ii + 1}
                        </span>
                        <span className='min-w-0 flex-1 truncate text-std-16N-170 text-solid-gray-800'>
                          {info.label}
                          {info.path && info.path !== info.label && (
                            <span className='ml-2 text-dns-14N-130 text-solid-gray-500'>
                              {info.path}
                            </span>
                          )}
                          {!info.available && (
                            <span className='ml-2 text-dns-14N-130 text-error-1'>
                              （ファイルなし）
                            </span>
                          )}
                        </span>
                        <button
                          type='button'
                          onClick={() => moveItem(oi, ii, -1)}
                          disabled={ii === 0}
                          className='shrink-0 rounded-6 p-1 text-solid-gray-500 hover:bg-solid-gray-100 disabled:opacity-30'
                          title='上へ'
                        >
                          <PiArrowUp className='size-4' />
                        </button>
                        <button
                          type='button'
                          onClick={() => moveItem(oi, ii, 1)}
                          disabled={ii === out.items.length - 1}
                          className='shrink-0 rounded-6 p-1 text-solid-gray-500 hover:bg-solid-gray-100 disabled:opacity-30'
                          title='下へ'
                        >
                          <PiArrowDown className='size-4' />
                        </button>
                        <button
                          type='button'
                          onClick={() => removeItem(oi, ii)}
                          className='shrink-0 rounded-6 p-1 text-solid-gray-500 hover:bg-solid-gray-100 hover:text-error-1'
                          title='この章を除外'
                        >
                          <PiTrash className='size-4' />
                        </button>
                      </div>
                    );
                  })}
                  <div className='mt-1 flex items-center gap-2'>
                    <PiPlus className='size-4 shrink-0 text-solid-gray-500' />
                    <select
                      value=''
                      onChange={(e) => {
                        addItem(oi, e.target.value);
                        e.target.value = '';
                      }}
                      className='rounded-6 border border-solid-gray-300 px-2 py-1 text-dns-14N-130 text-solid-gray-700'
                    >
                      <option value=''>Markdownファイルを追加</option>
                      {sectionOptions.length > 0 && (
                        <optgroup label='章（生成）'>
                          {sectionOptions.map((s) => (
                            <option key={`sec:${s.key}`} value={`sec:${s.key}`}>
                              {s.label}
                            </option>
                          ))}
                        </optgroup>
                      )}
                      {fileOptions.length > 0 && (
                        <optgroup label='その他ファイル'>
                          {fileOptions.map((f) => (
                            <option key={`file:${f.id}`} value={`file:${f.id}`}>
                              {f.rel_path}
                            </option>
                          ))}
                        </optgroup>
                      )}
                    </select>
                  </div>
                </div>
              </div>
            );
          })}
        </div>

        <div className='mt-3 flex items-center gap-2'>
          <input
            type='text'
            value={newOutputName}
            onChange={(e) => setNewOutputName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') addOutput();
            }}
            className='w-64 rounded-6 border border-solid-gray-300 px-2 py-1 text-std-16N-170'
            placeholder='出力ファイルを追加（名称）'
          />
          <select
            value={newOutputFormat}
            onChange={(e) => setNewOutputFormat(e.target.value as EditorComposeFormat)}
            className='shrink-0 rounded-6 border border-solid-gray-300 bg-white px-2 py-1 text-dns-14N-130 text-solid-gray-800'
            title='出力形式'
          >
            {EDITOR_COMPOSE_FORMATS.map((fmt) => (
              <option key={fmt} value={fmt}>
                .{fmt}
              </option>
            ))}
          </select>
          <Button type='button' variant='outline' size='sm' onClick={addOutput}>
            <span className='inline-flex items-center gap-1'>
              <PiFilePlus className='size-4' />
              出力ファイルを追加
            </span>
          </Button>
        </div>

        <div className='mt-5 flex flex-wrap items-center gap-3 border-t border-solid-gray-200 pt-4'>
          <Button
            type='button'
            variant='outline'
            size='md'
            disabled={actions.submitting || !dirty}
            onClick={onSave}
          >
            <span className='inline-flex items-center gap-1'>
              <PiFloppyDisk className='size-4' />
              定義を保存
            </span>
          </Button>
          <Button
            type='button'
            variant='solid-fill'
            size='md'
            disabled={
              !composeConfigured ||
              actions.submitting ||
              compose.phase === 'running' ||
              enabledCount === 0
            }
            onClick={() => onCompose('zip')}
          >
            Zipで書き出す
          </Button>
          {officeAvailable && (
            <Button
              type='button'
              variant='outline'
              size='md'
              disabled={
                !composeConfigured ||
                actions.submitting ||
                compose.phase === 'running' ||
                enabledCount === 0
              }
              onClick={() => onCompose('files')}
            >
              個別に開く
            </Button>
          )}
          {savedNotice && (
            <span className='text-dns-14N-130 text-blue-700'>定義を保存しました。</span>
          )}
          {compose.phase === 'error' && (
            <span className='text-dns-14N-130 text-error-1'>{compose.message}</span>
          )}
        </div>
        {compose.phase === 'running' && (
          <div className='mt-3'>
            <WaitingPicturePanel
              src={composeWaitingSrc}
              label='合成中です。しばらくお待ちください…'
              progress={compose.progress}
              step={compose.currentStep}
            />
          </div>
        )}

        {compose.phase === 'done' && compose.pack === 'files' && (
          <div className='mt-4 rounded-8 border border-blue-300 bg-blue-50 px-3 py-3 text-std-16N-170 text-solid-gray-800'>
            個別のファイルができました
            {compose.names?.length ? `（${compose.names.join(' / ')}）` : ''}。
            <ul className='mt-3 flex flex-col gap-2'>
              {(compose.files ?? []).map((file) => (
                <li key={file.object_key} className='flex flex-wrap items-center gap-3'>
                  <span className='text-dns-14N-130'>{file.name}</span>
                  <Button
                    type='button'
                    variant='outline'
                    size='sm'
                    disabled={openingKey === file.object_key}
                    onClick={() => openComposeFile(file)}
                  >
                    {openingKey === file.object_key
                      ? '開いています…'
                      : composeFileLabel(file.format)}
                  </Button>
                </li>
              ))}
            </ul>
            {openError && <p className='mt-2 text-dns-14N-130 text-error-1'>{openError}</p>}
            {compose.skipped && compose.skipped.length > 0 && (
              <ul className='mt-2 list-disc pl-5 text-dns-14N-130 text-amber-800'>
                {compose.skipped.map((s) => (
                  <li key={s.name}>
                    {s.name}: {s.reason}（生成をスキップしました）
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
        {compose.phase === 'done' && compose.pack !== 'files' && (
          <div className='mt-4 rounded-8 border border-blue-300 bg-blue-50 px-3 py-3 text-std-16N-170 text-solid-gray-800'>
            合成が完了しました{compose.names?.length ? `（${compose.names.join(' / ')}）` : ''}。
            {compose.delivery === 'carrier' && compose.objectKey && (
              <div className='mt-3 space-y-3'>
                <p className='text-dns-14N-130 leading-175 text-solid-gray-700'>
                  LGWAN 端末からは成果物を直接ダウンロードできません。「リンクファイル」を保存し、
                  データ持ち出し経路でインターネット接続端末へ移してから、ファイル内の URL
                  で取得してください。URL の有効期限はリンクファイル内に記載しています。
                </p>
                <Button
                  type='button'
                  variant='outline'
                  size='sm'
                  disabled={carrierLoading}
                  onClick={async () => {
                    setCarrierLoading(true);
                    try {
                      await downloadCarrier(compose.objectKey as string);
                    } finally {
                      setCarrierLoading(false);
                    }
                  }}
                >
                  <PiDownloadSimple className='size-4' />
                  {carrierLoading ? '取得中…' : `${compose.filename ?? '成果物'} のリンクファイル`}
                </Button>
              </div>
            )}
            {compose.url && (
              <Button
                type='button'
                variant='outline'
                size='sm'
                className='ml-3'
                onClick={() => triggerDownload(compose.url as string, compose.filename)}
              >
                ダウンロード
              </Button>
            )}
            {compose.skipped && compose.skipped.length > 0 && (
              <ul className='mt-2 list-disc pl-5 text-dns-14N-130 text-amber-800'>
                {compose.skipped.map((s) => (
                  <li key={s.name}>
                    {s.name}: {s.reason}（生成をスキップしました）
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </section>
  );
};

export const ProcuretechEditorPage = () => {
  const { config, unavailable } = useEditorConfig();
  // アプリ名・説明は「AIアプリの編集」（レジストリ）の内容に追従させ、取得前は既定値を使う。
  const { data: registryApp } = useFetchExApp(COMMON_EXAPPS_TEAM_ID, PROCURETECH_EDITOR_EXAPP_ID);
  const appTitle = (registryApp?.exAppName || '').trim() || 'Markdown エディタ';
  const appDescription =
    (registryApp?.description || '').trim() ||
    'プロジェクト内の文書（Markdown）を編集・校正し、Word / HTML などへ書き出します。';
  const howToUse = (registryApp?.howToUse || '').trim();
  const { projects, loadError: projectsError, mutate: mutateProjects } = useEditorProjects();
  const [projectId, setProjectId] = useState<string | null>(() => readEditorView().projectId);
  const {
    project,
    files,
    loadError: projectError,
    mutate: mutateProject,
  } = useEditorProject(projectId);
  const actions = useEditorActions();

  const [selectedPath, setSelectedPath] = useState<string | null>(() => readEditorView().selectedPath);
  const [draft, setDraft] = useState('');
  const [baseline, setBaseline] = useState('');
  const [binaryUrl, setBinaryUrl] = useState<string | null>(null);
  const [fileLoading, setFileLoading] = useState(false);

  const [activeTab, setActiveTab] = useState<string>(() => readEditorView().activeTab);
  const [helpOpen, setHelpOpen] = useState(false);
  const [viewMode, setViewMode] = useState<ViewMode>('split');
  const [previewStyle, setPreviewStyle] = useState<PreviewStyle>(() => {
    if (typeof window === 'undefined') return 'plain';
    const saved = window.localStorage.getItem(PREVIEW_STYLE_STORAGE_KEY);
    return saved === 'spec' || saved === 'numbered' || saved === 'plain' ? saved : 'plain';
  });
  const [savedNotice, setSavedNotice] = useState(false);
  const [fileModalOpen, setFileModalOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [listNames, setListNames] = useState<Record<string, string>>({});
  const [pageError, setPageError] = useState<string | null>(null);

  // 画像挿入・AI 図生成の挿入先（ツールバーコマンド実行時の TextArea API を保持）。
  const insertApiRef = useRef<TextAreaTextApi | null>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  // プレビュー用: 相対パス画像 → presigned URL のマップ（表示専用、保存内容には影響しない）。
  const [imageUrls, setImageUrls] = useState<Record<string, string>>({});

  // 画像挿入モーダルの状態（既存のプロジェクト画像から選択 or 新規アップロード）。
  const [imagePickerOpen, setImagePickerOpen] = useState(false);

  // AI 図生成モーダルの状態。プレビュー確定まで本文へは入れない。
  const [diagramOpen, setDiagramOpen] = useState(false);
  const [diagramDesc, setDiagramDesc] = useState('');
  const [diagramType, setDiagramType] = useState<'AI' | MermaidDiagramType>('AI');
  const [diagramStep, setDiagramStep] = useState<DiagramStep | null>(null);
  const [diagramPreview, setDiagramPreview] = useState<{ code: string; alt: string } | null>(null);
  const [diagramError, setDiagramError] = useState<string | null>(null);
  const diagramRunRef = useRef(0);
  const diagramLockRef = useRef(false);
  // 開いた時点の選択範囲。置換と「後ろに挿入」の位置に使う。
  const diagramTargetRef = useRef<{ start: number; end: number; hasSelection: boolean }>({
    start: 0,
    end: 0,
    hasSelection: false,
  });
  const diagramBusy = diagramStep !== null;

  // AI 文書校正（編集アシスト）モーダルの状態。
  const [aiEditOpen, setAiEditOpen] = useState(false);
  const [aiEditAction, setAiEditAction] = useState<AiEditAction>('rewrite');
  const [aiEditInstruction, setAiEditInstruction] = useState('');
  const [aiEditBusy, setAiEditBusy] = useState(false);
  const [aiEditError, setAiEditError] = useState<string | null>(null);
  const [aiEditResult, setAiEditResult] = useState<string | null>(null);
  // 実行時の対象範囲（選択が無ければ本文全体を対象にする）。
  const aiEditTargetRef = useRef<{
    start: number;
    end: number;
    hasSelection: boolean;
    text: string;
  }>({ start: 0, end: 0, hasSelection: false, text: '' });

  // ヒアリングシート → 章別 Markdown 生成モーダルの状態（テーマ選択→入力の2ステップ）。
  const [generateOpen, setGenerateOpen] = useState(false);
  const [generateStep, setGenerateStep] = useState<'theme' | 'inputs'>('theme');
  const [selectedTheme, setSelectedTheme] = useState<EditorGenerateTheme | null>(null);
  const [inputFiles, setInputFiles] = useState<Record<string, File | null>>({});
  const [generation, setGeneration] = useState<
    | { phase: 'idle' }
    | { phase: 'running'; requestId?: string; progress?: number; waitingReady?: boolean }
    | { phase: 'done'; files: string[] }
    | { phase: 'error'; message: string }
  >({ phase: 'idle' });
  const [genWaitingSrc, setGenWaitingSrc] = useState<string | null>(null);
  const genWaitingRef = useRef<string | null>(null);

  const setGenWaitingUrl = useCallback((url: string | null) => {
    if (genWaitingRef.current) URL.revokeObjectURL(genWaitingRef.current);
    genWaitingRef.current = url;
    setGenWaitingSrc(url);
  }, []);

  useEffect(
    () => () => {
      if (genWaitingRef.current) URL.revokeObjectURL(genWaitingRef.current);
    },
    [],
  );
  const generateThemes = config?.generate_themes ?? [];
  const allInputsSelected = !!selectedTheme && selectedTheme.inputs.every((i) => inputFiles[i.key]);

  const tree = useMemo(() => buildTree(files), [files]);
  const selected = useMemo(
    () => files.find((f) => f.rel_path === selectedPath) ?? null,
    [files, selectedPath],
  );
  const isEditable = selected ? TEXT_KINDS.has(selected.kind) : false;
  const isMarkdown = selected?.kind === 'markdown';
  const isDirty = isEditable && draft !== baseline;
  const storageOk = config?.storage_configured !== false;

  // プレビュー・スタイルの選択を保存する（次回以降も維持）。
  useEffect(() => {
    if (typeof window === 'undefined') return;
    window.localStorage.setItem(PREVIEW_STYLE_STORAGE_KEY, previewStyle);
  }, [previewStyle]);

  // 編集ペインとプレビューペインのスクロール連動（Markdown の分割表示時のみ）。
  const editorWrapRef = useRef<HTMLDivElement>(null);
  const previewRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (viewMode !== 'split' || !isMarkdown) return;
    const wrap = editorWrapRef.current;
    const preview = previewRef.current;
    if (!wrap || !preview) return;
    const scroller =
      wrap.querySelector<HTMLElement>('.w-md-editor-area') ??
      wrap.querySelector<HTMLElement>('.w-md-editor-content');
    if (!scroller) return;

    let lock: 'editor' | 'preview' | null = null;
    const ratioOf = (el: HTMLElement) =>
      el.scrollTop / Math.max(1, el.scrollHeight - el.clientHeight);
    const onEditorScroll = () => {
      if (lock === 'preview') {
        lock = null;
        return;
      }
      lock = 'editor';
      preview.scrollTop = ratioOf(scroller) * (preview.scrollHeight - preview.clientHeight);
    };
    const onPreviewScroll = () => {
      if (lock === 'editor') {
        lock = null;
        return;
      }
      lock = 'preview';
      scroller.scrollTop = ratioOf(preview) * (scroller.scrollHeight - scroller.clientHeight);
    };
    scroller.addEventListener('scroll', onEditorScroll);
    preview.addEventListener('scroll', onPreviewScroll);
    return () => {
      scroller.removeEventListener('scroll', onEditorScroll);
      preview.removeEventListener('scroll', onPreviewScroll);
    };
  }, [viewMode, isMarkdown]);

  // 日本語変換の予測候補を Tab で選ぶとき、エディタのインデントに渡さない。
  useEffect(() => {
    const root = editorWrapRef.current;
    if (!root || !isEditable || fileLoading) return;
    if (isMarkdown && viewMode === 'preview') return;
    return bindEditorImeTabGuard(root);
  }, [fileLoading, isEditable, isMarkdown, selectedPath, viewMode]);

  // 生成ステータスのポーリング（成功時に ExApp 側が結果 zip を取り込む）。
  // generation 全体を依存にしない（進捗更新のたびに interval がリセットされると待ち画像取得が遅れる）。
  const runningRequestId = generation.phase === 'running' ? generation.requestId : null;
  useEffect(() => {
    if (!runningRequestId || !projectId) return;
    let stop = false;
    const poll = async () => {
      if (stop) return;
      try {
        const res = await fetchGeneration(projectId, runningRequestId);
        const status = String(res.status ?? '').toLowerCase();
        if (status === 'success') {
          setGeneration({ phase: 'done', files: res.files ?? [] });
          await mutateProject();
          mutateProjects();
        } else if (status === 'error') {
          setGeneration({ phase: 'error', message: res.error || '生成に失敗しました。' });
        } else {
          setGeneration({
            phase: 'running',
            requestId: runningRequestId,
            progress: res.progress,
            waitingReady: res.waiting_ready,
          });
          if (res.waiting_ready && !genWaitingRef.current) {
            void fetchGenerationWaitingBlob(projectId, runningRequestId)
              .then((blob) => {
                setGenWaitingUrl(URL.createObjectURL(blob));
                void mutateProject();
              })
              .catch(() => undefined);
          }
        }
      } catch (_e) {
        setGeneration({ phase: 'error', message: '生成状況の取得に失敗しました。' });
      }
    };
    void poll();
    const timer = window.setInterval(poll, 2500);
    return () => {
      stop = true;
      window.clearInterval(timer);
    };
  }, [runningRequestId, projectId, mutateProject, mutateProjects, setGenWaitingUrl]);

  // プロジェクト選択タブへ戻った際は一覧を再検証する。
  // （ファイル追加/複製/削除は単一プロジェクトしか mutate しないため、
  //  一覧側の file_count が古いまま 0 表示になるのを防ぐ。）
  useEffect(() => {
    if (activeTab === PROJECTS_TAB) mutateProjects();
  }, [activeTab, mutateProjects]);

  const openProject = (id: string) => {
    setProjectId(id);
    setSelectedPath(null);
    setDraft('');
    setBaseline('');
    setBinaryUrl(null);
    setActiveTab(EDIT_TAB);
    setSavedNotice(false);
    setPageError(null);
  };

  const [searchParams, setSearchParams] = useSearchParams();
  const openedFromQuery = useRef<string | null>(null);
  useEffect(() => {
    const id = searchParams.get('project');
    if (!id) {
      openedFromQuery.current = null;
      return;
    }
    if (openedFromQuery.current === id) return;
    openedFromQuery.current = id;
    openProject(id);
    const file = searchParams.get('file');
    if (file) setSelectedPath(file);
    const next = new URLSearchParams(searchParams);
    next.delete('project');
    next.delete('file');
    setSearchParams(next, { replace: true });
  }, [searchParams, setSearchParams]);

  useEffect(() => {
    const view =
      activeTab === PROJECTS_TAB || !projectId
        ? { projectId: null, activeTab: PROJECTS_TAB, selectedPath: null }
        : { projectId, activeTab, selectedPath };
    try {
      sessionStorage.setItem(EDITOR_VIEW_KEY, JSON.stringify(view));
    } catch {
      /* 保存できなくても画面は動く */
    }
  }, [activeTab, projectId, selectedPath]);

  useEffect(() => {
    if (!projectId || projectError !== 'プロジェクトが見つかりません。') return;
    setProjectId(null);
    setSelectedPath(null);
    setActiveTab(PROJECTS_TAB);
  }, [projectError, projectId]);

  const openFile = async (path: string) => {
    setFileModalOpen(false);
    setSelectedPath(path);
    setSavedNotice(false);
    setBinaryUrl(null);
    const f = files.find((x) => x.rel_path === path);
    if (!f || !projectId) return;
    setFileLoading(true);
    try {
      const content = await fetchFileContent(projectId, path);
      if (TEXT_KINDS.has(f.kind)) {
        setDraft(content.content ?? '');
        setBaseline(content.content ?? '');
      } else {
        setDraft('');
        setBaseline('');
        setBinaryUrl(content.download_url ?? null);
      }
    } catch (_e) {
      setPageError('ファイルの読み込みに失敗しました。');
    } finally {
      setFileLoading(false);
    }
  };

  const restoredFile = useRef(false);
  useEffect(() => {
    if (restoredFile.current || !projectId || !selectedPath || files.length === 0) return;
    if (!files.some((file) => file.rel_path === selectedPath)) return;
    restoredFile.current = true;
    void openFile(selectedPath);
  }, [files, projectId, selectedPath]);

  const onSave = useCallback(async () => {
    if (!selected || !projectId || !isEditable) return;
    const res = await actions.saveFile(projectId, selected.rel_path, draft);
    if (res) {
      setBaseline(draft);
      setSavedNotice(true);
      window.setTimeout(() => setSavedNotice(false), 2000);
      mutateProject();
    }
  }, [actions, draft, isEditable, mutateProject, projectId, selected]);

  // ブラウザの「ページを保存」ではなく、開いているファイルを保存する。
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
      if (e.key.toLowerCase() !== 's') return;
      if (activeTab !== EDIT_TAB || !isEditable) return;
      e.preventDefault();
      e.stopPropagation();
      if (!isDirty || actions.submitting) return;
      void onSave();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [actions.submitting, activeTab, isDirty, isEditable, onSave]);

  const onCreateProject = async () => {
    const name = newProjectName.trim();
    if (!name) return;
    const created = await actions.createProject(name);
    if (created) {
      setNewProjectName('');
      mutateProjects();
      openProject(created.id);
    }
  };

  const onSaveProjectName = async (id: string) => {
    const nextName = (listNames[id] ?? '').trim();
    const current = projects.find((p) => p.id === id);
    if (!current || !nextName || nextName === current.name) return;
    const updated = await actions.renameProject(id, nextName);
    if (updated) {
      await mutateProjects();
      if (projectId === id) await mutateProject();
    }
  };

  const onDeleteProject = async (id: string, name: string) => {
    if (
      !window.confirm(
        `プロジェクト「${name}」を削除しますか？（フォルダ内のファイルも削除されます）`,
      )
    ) {
      return;
    }
    const ok = await actions.deleteProject(id);
    if (ok) {
      if (projectId === id) {
        setProjectId(null);
        setActiveTab(PROJECTS_TAB);
      }
      mutateProjects();
    }
  };

  const onNewFile = async () => {
    if (!projectId) return;
    const name = window.prompt(
      '新規 Markdown ファイル名（フォルダは 図/メモ.md のように指定可）',
      '新規ドキュメント.md',
    );
    if (!name) return;
    const path = name.endsWith('.md') ? name : `${name}.md`;
    if (files.some((f) => f.rel_path === path)) {
      window.alert('同名のファイルが既に存在します。');
      return;
    }
    const res = await actions.saveFile(
      projectId,
      path,
      `# ${baseName(path).replace(/\.md$/, '')}\n\n`,
    );
    if (res) {
      await mutateProject();
      mutateProjects();
      openFile(path);
    }
  };

  const onUpload = async (fileList: FileList | null) => {
    if (!fileList || fileList.length === 0 || !projectId) return;
    const picked = Array.from(fileList);
    const images = picked.filter((file) => /\.(png|jpe?g|gif|webp|svg)$/i.test(file.name));
    const docs = picked.filter((file) => !images.includes(file));
    if (images.length > 0) {
      window.alert(
        '画像はファイル管理からは追加できません。エディタの画像ボタンから挿入してください（images フォルダに保存されます）。',
      );
    }
    for (const file of docs) {
      const content_b64 = await fileToBase64(file);
      await actions.uploadFile(projectId, { filename: file.name, content_b64 });
    }
    if (docs.length > 0) {
      mutateProject();
      mutateProjects();
    }
  };

  const onRenamePath = async (path: string) => {
    if (!projectId) return;
    const next = window.prompt('新しいパス名', path);
    if (!next || next === path) return;
    if (files.some((f) => f.rel_path === next)) {
      window.alert('同名のファイルが既に存在します。');
      return;
    }
    const res = await actions.renameFile(projectId, path, next);
    if (res) {
      if (selectedPath === path) setSelectedPath(next);
      mutateProject();
    }
  };

  const onDuplicatePath = async (path: string) => {
    if (!projectId) return;
    const res = await actions.duplicateFile(projectId, path);
    if (res) {
      mutateProject();
      mutateProjects();
    }
  };

  const onDeletePath = async (path: string) => {
    if (!projectId) return;
    if (!window.confirm(`「${path}」を削除しますか？`)) return;
    const ok = await actions.deleteFile(projectId, path);
    if (ok) {
      if (selectedPath === path) {
        setSelectedPath(null);
        setDraft('');
        setBaseline('');
      }
      mutateProject();
      mutateProjects();
    }
  };

  // 生成モーダルを開く（テーマ選択ステップから）。
  const onOpenGenerate = () => {
    setGeneration({ phase: 'idle' });
    setGenWaitingUrl(null);
    setSelectedTheme(null);
    setInputFiles({});
    setGenerateStep('theme');
    setGenerateOpen(true);
  };

  // テーマを選び、入力（ヒアリングシート）ステップへ進む。
  const onPickTheme = (theme: EditorGenerateTheme) => {
    setSelectedTheme(theme);
    setInputFiles({});
    setGeneration({ phase: 'idle' });
    setGenerateStep('inputs');
  };

  // テーマ入力の様式（ヒアリングシート）を取得してダウンロードする。
  const onDownloadTemplate = async (inputKey: string) => {
    if (!selectedTheme) return;
    const res = await actions.downloadInputTemplate(selectedTheme.id, inputKey);
    if (res?.download_url) {
      window.open(res.download_url, '_blank', 'noopener');
    }
  };

  // 選択テーマのヒアリングシート（複数）から章別 Markdown 生成を開始する。
  const onStartGenerate = async () => {
    if (!projectId || !selectedTheme || !allInputsSelected) return;
    if (generation.phase === 'running') return;
    setGeneration({ phase: 'running' });
    setGenWaitingUrl(null);
    try {
      const inputs: Record<string, string> = {};
      for (const spec of selectedTheme.inputs) {
        const file = inputFiles[spec.key];
        if (!file) {
          setGeneration({ phase: 'error', message: 'ファイルが選択されていません。' });
          return;
        }
        inputs[spec.key] = await fileToBase64(file);
      }
      const res = await actions.startGeneration(projectId, {
        theme: selectedTheme.id,
        inputs,
      });
      if (!res) {
        setGeneration({
          phase: 'error',
          message: '生成を開始できませんでした。もう一度お試しください。',
        });
        return;
      }
      if (res.request_id) {
        setGeneration({ phase: 'running', requestId: res.request_id });
      } else if (res.error) {
        setGeneration({ phase: 'error', message: res.error });
      } else {
        setGeneration({ phase: 'error', message: '生成を開始できませんでした。' });
      }
    } catch {
      setGeneration({ phase: 'error', message: '生成を開始できませんでした。' });
    }
  };

  // --- 画像挿入 / AI 図生成 -----------------------------------------------
  // ツールバーコマンドが保持した TextArea API へ挿入する（無ければ末尾に追記）。
  const insertAtCursor = useCallback((text: string) => {
    const api = insertApiRef.current;
    if (api) {
      api.replaceSelection(text);
    } else {
      setDraft((d) => (d ? `${d}\n\n${text}` : text));
    }
  }, []);

  // ツールバーの画像ボタン: 挿入先 API を控えて画像選択モーダルを開く。
  const onOpenImagePicker = useCallback((api: TextAreaTextApi) => {
    insertApiRef.current = api;
    setImagePickerOpen(true);
  }, []);

  // モーダル内「新しい画像をアップロード」: 隠しファイル入力を開く。
  const onInsertImageClick = useCallback(() => {
    imageInputRef.current?.click();
  }, []);

  const onOpenDiagram = useCallback((state: ExecuteState, api: TextAreaTextApi) => {
    insertApiRef.current = api;
    const sel = state.selection;
    const selectedText = state.selectedText ?? '';
    const hasSelection = selectedText.trim().length > 0 && sel != null;
    diagramTargetRef.current = hasSelection
      ? { start: sel?.start ?? 0, end: sel?.end ?? 0, hasSelection: true }
      : { start: 0, end: 0, hasSelection: false };
    setDiagramDesc(selectedText.trim());
    setDiagramPreview(null);
    setDiagramStep(null);
    setDiagramError(null);
    setDiagramOpen(true);
  }, []);

  // 画像をプロジェクトフォルダ（images/）へアップロードし、相対パスで本文へ埋め込む。
  const onImagePicked = async (fileList: FileList | null) => {
    const file = fileList?.[0];
    if (!file || !projectId) return;
    const content_b64 = await fileToBase64(file);
    const f = await actions.uploadFile(projectId, {
      filename: file.name,
      content_b64,
      dir: 'images',
    });
    if (f) {
      await mutateProject();
      mutateProjects();
      const alt = baseName(f.rel_path).replace(/\.[^.]+$/, '');
      insertAtCursor(markdownImage(alt, f.rel_path));
      setImagePickerOpen(false);
    }
  };

  // 既にプロジェクト内にある画像を本文へ挿入する（相対パスで参照）。
  const onInsertExistingImage = (f: EditorFile) => {
    const alt = baseName(f.rel_path).replace(/\.[^.]+$/, '');
    insertAtCursor(markdownImage(alt, f.rel_path));
    setImagePickerOpen(false);
  };

  // 既存「ダイアグラムを生成」と同じ genU predict + プロンプトで Mermaid を作り、
  // モーダルで見せてから ```mermaid として挿入する。PNG 化は書き出し時。
  const onGenerateDiagram = async () => {
    const desc = diagramDesc.trim();
    if (!desc || diagramLockRef.current) return;
    const modelId = resolveSelectedModelId();
    const model = modelId ? findModelByModelId(modelId) : undefined;
    if (!modelId || !model) {
      setDiagramError('利用可能な生成 AI モデルがありません。管理者に確認してください。');
      return;
    }
    const run = diagramRunRef.current + 1;
    diagramRunRef.current = run;
    diagramLockRef.current = true;
    const alive = () => diagramRunRef.current === run;
    let stage: DiagramStep = 'prompt';
    setDiagramStep(stage);
    setDiagramPreview(null);
    setDiagramError(null);
    try {
      const prompter = getPrompter(modelId);
      let type: MermaidDiagramType = diagramType === 'AI' ? 'flowchart' : diagramType;
      if (diagramType === 'AI') {
        const selReq: PredictRequest = {
          model,
          id: 'procuretech-editor-diagram',
          messages: [
            { role: 'system', content: prompter.diagramPrompt({ determineType: true }) },
            { role: 'user', content: `<content>${desc}</content>` },
          ],
        };
        const sel = await predict(selReq);
        if (!alive()) return;
        type = resolveMermaidType(sel);
      }
      stage = 'mermaid';
      setDiagramStep(stage);
      const req: PredictRequest = {
        model,
        id: 'procuretech-editor-diagram',
        messages: [
          {
            role: 'system',
            content: prompter.diagramPrompt({ determineType: false, diagramType: type }),
          },
          { role: 'user', content: `<content>${desc}</content>` },
        ],
      };
      const res = await predict(req);
      if (!alive()) return;
      const code = normalizeDiagramCode(extractDiagramCode(res));
      if (!code) {
        setDiagramError('図を生成できませんでした。説明を具体的にして再度お試しください。');
        setDiagramStep(null);
        return;
      }
      if (!alive()) return;
      setDiagramPreview({ code, alt: MERMAID_DIAGRAM_TYPES[type] });
      setDiagramStep(null);
    } catch (_e) {
      if (!alive()) return;
      setDiagramError('図の生成中にエラーが発生しました。時間をおいて再度お試しください。');
      setDiagramStep(null);
    } finally {
      if (diagramRunRef.current === run) diagramLockRef.current = false;
    }
  };

  // プレビューした Mermaid を、選択の置換か直後への挿入で本文へ入れる。画像化は書き出し時。
  const onInsertDiagram = (mode: 'replace' | 'insert') => {
    const preview = diagramPreview;
    if (!preview || diagramBusy) return;
    const fence = `\n\n\`\`\`mermaid\n${preview.code}\n\`\`\`\n`;
    const target = diagramTargetRef.current;
    if (target.hasSelection) {
      setDraft((cur) => {
        const doc = cur ?? '';
        const before = doc.slice(0, target.start);
        const after = doc.slice(target.end);
        const selected = doc.slice(target.start, target.end);
        const mid = mode === 'replace' ? fence : `${selected}${fence}`;
        return before + mid + after;
      });
    } else {
      insertAtCursor(fence);
    }
    setDiagramOpen(false);
    setDiagramDesc('');
    setDiagramPreview(null);
    setDiagramStep(null);
  };

  // --- AI 文書校正（編集アシスト） ---------------------------------------
  // ツールバーの AI ボタン実行時に、選択範囲（無ければ本文全体）を対象として控える。
  const onOpenAiEdit = useCallback(
    (state: ExecuteState, api: TextAreaTextApi) => {
      insertApiRef.current = api;
      const sel = state.selection;
      const selectedText = state.selectedText ?? '';
      const hasSelection = selectedText.trim().length > 0 && sel != null;
      aiEditTargetRef.current = hasSelection
        ? {
            start: sel?.start ?? 0,
            end: sel?.end ?? 0,
            hasSelection: true,
            text: selectedText,
          }
        : { start: 0, end: 0, hasSelection: false, text: draft ?? '' };
      setAiEditResult(null);
      setAiEditError(null);
      setAiEditInstruction('');
      setAiEditOpen(true);
    },
    [draft],
  );

  // 選択範囲（または本文全体）に対して AI 操作を実行し、結果を控える（自動では反映しない）。
  const onRunAiEdit = async () => {
    const target = aiEditTargetRef.current.text.trim();
    if (!target) {
      setAiEditError('対象のテキストがありません。本文を入力するか選択してください。');
      return;
    }
    const modelId = resolveSelectedModelId();
    const model = modelId ? findModelByModelId(modelId) : undefined;
    if (!modelId || !model) {
      setAiEditError('利用可能な生成 AI モデルがありません。管理者に確認してください。');
      return;
    }
    const preset = AI_EDIT_ACTIONS.find((a) => a.value === aiEditAction);
    if (!preset) return;
    setAiEditBusy(true);
    setAiEditError(null);
    try {
      const extra = aiEditInstruction.trim();
      const system = [
        'あなたは日本語の文書編集アシスタントです。',
        preset.instruction,
        extra ? `追加の指示: ${extra}` : '',
        '出力は編集後の本文のみを返し、前置き・説明・コードフェンスは付けないでください。',
        '元の Markdown 記法（見出し・表・箇条書き・リンク・画像）は保持してください。',
      ]
        .filter(Boolean)
        .join('\n');
      const req: PredictRequest = {
        model,
        id: 'procuretech-editor-ai-edit',
        messages: [
          { role: 'system', content: system },
          { role: 'user', content: `<content>\n${aiEditTargetRef.current.text}\n</content>` },
        ],
      };
      const res = await predict(req);
      const cleaned = stripCodeFence(res);
      if (!cleaned) {
        setAiEditError('結果を生成できませんでした。指示を具体的にして再度お試しください。');
        return;
      }
      setAiEditResult(cleaned);
    } catch (_e) {
      setAiEditError('AI 処理中にエラーが発生しました。時間をおいて再度お試しください。');
    } finally {
      setAiEditBusy(false);
    }
  };

  // 生成結果を本文へ反映する（置換 or 対象の後ろに挿入）。api に依存せず draft を直接編集。
  const applyAiEdit = useCallback(
    (mode: 'replace' | 'insert') => {
      const result = aiEditResult;
      if (result == null) return;
      const t = aiEditTargetRef.current;
      setDraft((cur) => {
        const doc = cur ?? '';
        if (t.hasSelection) {
          const before = doc.slice(0, t.start);
          const after = doc.slice(t.end);
          const mid = mode === 'replace' ? result : `${doc.slice(t.start, t.end)}\n\n${result}`;
          return before + mid + after;
        }
        // 選択が無い場合は本文全体が対象。
        return mode === 'replace' ? result : `${doc}\n\n${result}`;
      });
      setAiEditOpen(false);
      setAiEditResult(null);
    },
    [aiEditResult],
  );

  // ツールバーのコマンド一式（画像＝アップロード埋め込み、AI 図生成を含む）。
  const editorCommands = useMemo<ICommand[]>(() => {
    const imageCommand: ICommand = {
      name: 'image',
      keyCommand: 'image',
      buttonProps: {
        'aria-label': '画像を挿入',
        title: '画像を挿入（プロジェクト内の画像から選択 / 新規アップロード）',
      },
      icon: <PiImage style={{ width: 16, height: 16 }} />,
      execute: (_state, api) => onOpenImagePicker(api),
    };
    const diagramCommand: ICommand = {
      name: 'ai-diagram',
      keyCommand: 'ai-diagram',
      buttonProps: {
        'aria-label': 'AI で図を生成',
        title: '選択した文章から図を作り、確認してから Mermaid として挿入',
      },
      icon: <PiTreeStructure style={{ width: 16, height: 16 }} />,
      execute: (state, api) => onOpenDiagram(state, api),
    };
    return [
      headingGroup,
      commands.divider,
      commands.bold,
      commands.italic,
      commands.strikethrough,
      commands.hr,
      commands.divider,
      commands.link,
      commands.quote,
      commands.code,
      commands.codeBlock,
      imageCommand,
      insertTable,
      diagramCommand,
      commands.divider,
      commands.unorderedListCommand,
      commands.orderedListCommand,
      commands.checkedListCommand,
    ];
  }, [onOpenImagePicker, onOpenDiagram]);

  // ツールバー右端：AI 文書校正（選択＝その部分、未選択＝本文全体を編集）。
  // 左のアイコン列と同じ行に置く（別行に落ちるとエディタが1行分狭くなる）。
  const editorExtraCommands = useMemo<ICommand[]>(() => {
    const aiEditCommand: ICommand = {
      name: 'ai-edit',
      keyCommand: 'ai-edit',
      buttonProps: {
        'aria-label': 'AI文書校正',
        title: 'AI文書校正（選択部分／本文全体を加筆・要約・整形・リライト）',
      },
      icon: (
        <span className='inline-flex items-center gap-1 whitespace-nowrap text-[13px] leading-none'>
          <PiMagicWand style={{ width: 16, height: 16 }} />
          AI文書校正
        </span>
      ),
      execute: (state, api) => onOpenAiEdit(state, api),
    };
    return [aiEditCommand];
  }, [onOpenAiEdit]);

  const imagePaths = useMemo(
    () => files.filter((f) => f.kind === 'image').map((f) => f.rel_path),
    [files],
  );

  // プレビューに現れる相対パス画像の presigned URL を必要に応じて取得・キャッシュする。
  useEffect(() => {
    if (!projectId) return;
    const need = extractImageSources(draft).filter((p) => {
      if (imageUrls[p]) return false;
      return resolveProjectImagePath(p, selectedPath ?? '', imagePaths) != null;
    });
    if (need.length === 0) return;
    let cancelled = false;
    (async () => {
      const entries = await Promise.all(
        need.map(async (p) => {
          const rel = resolveProjectImagePath(p, selectedPath ?? '', imagePaths);
          if (!rel) return [p, ''] as const;
          try {
            const c = await fetchFileContent(projectId, rel);
            return [p, c.download_url ?? ''] as const;
          } catch {
            return [p, ''] as const;
          }
        }),
      );
      if (cancelled) return;
      const add = Object.fromEntries(entries.filter(([, u]) => u));
      if (Object.keys(add).length > 0) {
        setImageUrls((prev) => ({ ...prev, ...add }));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [draft, imagePaths, imageUrls, projectId, selectedPath]);

  // プロジェクト内の画像ファイル一覧（画像選択モーダル用）。
  const projectImages = useMemo(() => files.filter((f) => f.kind === 'image'), [files]);

  // 画像選択モーダルを開いたら、サムネイル用に presigned URL を取得・キャッシュする。
  useEffect(() => {
    if (!imagePickerOpen || !projectId) return;
    const need = projectImages.map((f) => f.rel_path).filter((p) => !imageUrls[p]);
    if (need.length === 0) return;
    let cancelled = false;
    (async () => {
      const entries = await Promise.all(
        need.map(async (p) => {
          try {
            const c = await fetchFileContent(projectId, p);
            return [p, c.download_url ?? ''] as const;
          } catch {
            return [p, ''] as const;
          }
        }),
      );
      if (cancelled) return;
      const add = Object.fromEntries(entries.filter(([, u]) => u));
      if (Object.keys(add).length > 0) setImageUrls((prev) => ({ ...prev, ...add }));
    })();
    return () => {
      cancelled = true;
    };
  }, [imagePickerOpen, projectImages, projectId, imageUrls]);

  // 保存内容は相対パスのまま。プレビュー時だけ presigned URL へ差し替える。
  const previewSource = useMemo(
    () => rewriteImageSources(draft || '（本文がありません）', imageUrls),
    [draft, imageUrls],
  );

  const viewBtn = (mode: ViewMode, label: string, icon: ReactNode) => (
    <button
      type='button'
      onClick={() => setViewMode(mode)}
      className={
        mode === viewMode
          ? 'flex items-center gap-1 rounded-4 bg-blue-900 px-2.5 py-1.5 text-dns-14N-130 text-white'
          : 'flex items-center gap-1 rounded-4 px-2.5 py-1.5 text-dns-14N-130 text-solid-gray-700 hover:bg-solid-gray-50'
      }
      aria-pressed={mode === viewMode}
    >
      {icon}
      {label}
    </button>
  );

  const tabBtn = (key: string, label: string) => (
    <button
      key={key}
      type='button'
      onClick={() => setActiveTab(key)}
      className={
        key === activeTab
          ? 'whitespace-nowrap border-b-2 border-blue-900 px-3 py-2 text-std-16B-150 text-blue-900'
          : 'whitespace-nowrap px-3 py-2 text-std-16N-170 text-solid-gray-700 hover:text-blue-900'
      }
    >
      {label}
    </button>
  );

  return (
    <LayoutBody>
      <PageTitle title={appTitle} />

      <div
        className={
          activeTab === EDIT_TAB
            ? 'mx-auto flex h-[calc(100dvh-var(--header-height))] w-full max-w-(--page-width) flex-col gap-2 overflow-hidden px-4 py-2 lg:px-6'
            : 'mx-auto flex w-full max-w-(--page-width) flex-col gap-3 p-4 lg:p-6'
        }
      >
        {activeTab === EDIT_TAB ? (
          <div className='flex min-w-0 items-baseline gap-3'>
            <h1 className='shrink-0 text-std-16B-170 text-solid-gray-900'>{appTitle}</h1>
            {appDescription && (
              <p className='truncate text-dns-14N-130 text-solid-gray-600' title={appDescription}>
                {appDescription}
              </p>
            )}
          </div>
        ) : (
          <ManagedAppHeader
            teamId={COMMON_EXAPPS_TEAM_ID}
            exAppId={PROCURETECH_EDITOR_EXAPP_ID}
            fallbackTitle='Markdown エディタ'
            fallbackDescription='プロジェクト内の文書（Markdown）を編集・校正し、Word / HTML などへ書き出します。'
            hideHowTo={true}
          />
        )}

        {unavailable && (
          <div
            className='rounded-8 border border-amber-300 bg-amber-50 px-4 py-2 text-dns-14N-130 text-solid-gray-800'
            role='status'
          >
            {appTitle}は現在利用できません（サービス未起動）。
            {config?.error ? ` ${config.error}` : ''}
          </div>
        )}
        {!unavailable && !storageOk && (
          <div
            className='rounded-8 border border-amber-300 bg-amber-50 px-4 py-2 text-dns-14N-130 text-solid-gray-800'
            role='status'
          >
            ストレージ（S3 互換）が未設定のため、保存・アップロードに失敗する可能性があります。
          </div>
        )}
        {(pageError || projectsError || projectError || actions.error) && (
          <div
            className='rounded-8 border border-error-2 bg-error-3 px-4 py-2 text-dns-14N-130 text-error-1'
            role='alert'
          >
            {pageError || projectsError || projectError || actions.error}
          </div>
        )}

        <div className='flex flex-wrap items-center justify-between gap-2'>
          <div className='flex flex-wrap gap-1 overflow-x-auto border-b border-solid-gray-300'>
            {tabBtn(PROJECTS_TAB, 'プロジェクト選択')}
            {tabBtn(EDIT_TAB, '編集')}
            {tabBtn(EXPORT_TAB, '書き出し・統合')}
          </div>
          <Button
            type='button'
            variant='outline'
            size='sm'
            className='inline-flex items-center gap-1'
            onClick={() => setHelpOpen(true)}
          >
            <PiBookOpenBold aria-hidden={true} className='size-4' />
            使い方
          </Button>
        </div>

        {activeTab === PROJECTS_TAB && (
          <section className='flex flex-col gap-3'>
            <div className='flex flex-wrap items-end justify-between gap-2'>
              <h2 className='text-std-18B-160 text-solid-gray-900'>プロジェクト一覧</h2>
              <div className='flex items-end gap-2'>
                <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                  新規プロジェクト名
                  <input
                    type='text'
                    value={newProjectName}
                    onChange={(e) => setNewProjectName(e.target.value)}
                    placeholder='20250902_調達管理システム更新'
                    className='w-64 rounded-8 border border-solid-gray-300 px-3 py-1.5 text-std-16N-170'
                  />
                </label>
                <Button
                  type='button'
                  variant='solid-fill'
                  size='sm'
                  disabled={actions.submitting || !newProjectName.trim()}
                  onClick={onCreateProject}
                >
                  <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                    <PiFilePlus className='size-4' />
                    作成
                  </span>
                </Button>
              </div>
            </div>
            <div className='overflow-x-auto rounded-8 border border-solid-gray-300'>
              <table className='w-full min-w-[56rem] border-collapse text-dns-14N-130'>
                <thead>
                  <tr className='border-b border-solid-gray-300 bg-solid-gray-50 text-left text-solid-gray-600'>
                    <th className='w-3/5 min-w-[32rem] px-3 py-2'>プロジェクト名</th>
                    <th className='px-3 py-2'>作成日時</th>
                    <th className='px-3 py-2'>ファイル数</th>
                    <th className='px-3 py-2 text-right'>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {projects.length === 0 ? (
                    <tr>
                      <td colSpan={4} className='px-3 py-6 text-center text-solid-gray-500'>
                        プロジェクトがありません。右上から新規作成してください。
                      </td>
                    </tr>
                  ) : (
                    projects.map((p) => (
                      <tr key={p.id} className='border-b border-solid-gray-200 last:border-b-0'>
                        <td className='w-3/5 min-w-[32rem] px-3 py-2'>
                          <div className='flex items-center gap-2'>
                            <Input
                              id={`editor-project-name-${p.id}`}
                              blockSize='sm'
                              className='w-full min-w-0'
                              aria-label='プロジェクト名'
                              value={listNames[p.id] ?? p.name}
                              onChange={(e) =>
                                setListNames((prev) => ({ ...prev, [p.id]: e.target.value }))
                              }
                              onBlur={() => void onSaveProjectName(p.id)}
                            />
                            {p.id === projectId && (
                              <span className='shrink-0 rounded-full bg-blue-100 px-2 py-0.5 text-dns-14N-130 text-blue-900'>
                                選択中
                              </span>
                            )}
                          </div>
                        </td>
                        <td className='px-3 py-2 text-solid-gray-600'>
                          {new Date(p.created_at).toLocaleString('ja-JP')}
                        </td>
                        <td className='px-3 py-2 text-solid-gray-700'>{p.file_count}</td>
                        <td className='px-3 py-2 text-right'>
                          <span className='inline-flex gap-2'>
                            <Button
                              type='button'
                              variant='outline'
                              size='sm'
                              onClick={() => openProject(p.id)}
                            >
                              開く
                            </Button>
                            <Button
                              type='button'
                              variant='outline'
                              size='sm'
                              disabled={actions.submitting}
                              onClick={() => onDeleteProject(p.id, p.name)}
                            >
                              削除
                            </Button>
                          </span>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </section>
        )}

        {activeTab === EDIT_TAB && !project && (
          <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
            「プロジェクト選択」タブからプロジェクトを開いてください。
          </div>
        )}

        {activeTab === EDIT_TAB && project && (
          <div className='flex min-h-0 flex-1 flex-col gap-2'>
            <div className='flex flex-wrap items-center gap-2 rounded-8 border border-solid-gray-300 px-3 py-2'>
              <Button
                type='button'
                variant='outline'
                size='sm'
                onClick={() => setFileModalOpen(true)}
              >
                <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                  <PiFolders className='size-4' />
                  ファイル管理
                </span>
              </Button>

              {config?.generate_configured !== false && (
                <Button type='button' variant='outline' size='sm' onClick={onOpenGenerate}>
                  <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                    <PiTable className='size-4' />
                    ヒアリングシートから生成
                  </span>
                </Button>
              )}

              <span className='flex flex-wrap items-center gap-1.5 text-std-14N-160'>
                <PiFolders className='size-4 shrink-0 text-solid-gray-500' />
                <span className='font-medium text-solid-gray-800'>{project.name}</span>
                <span className='text-solid-gray-400'>/</span>
                <PiFileText className='size-4 shrink-0 text-solid-gray-500' />
                <span className='text-std-16B-150 text-solid-gray-900'>
                  {selected ? selected.rel_path : '（ファイル未選択）'}
                </span>
                {isDirty && (
                  <span className='rounded-full bg-amber-100 px-2 py-0.5 text-dns-14N-130 text-amber-800'>
                    未保存
                  </span>
                )}
                {savedNotice && (
                  <span className='rounded-full bg-blue-100 px-2 py-0.5 text-dns-14N-130 text-blue-900'>
                    保存しました
                  </span>
                )}
              </span>

              <span className='ml-auto flex items-center gap-2'>
                {isMarkdown && viewMode !== 'edit' && (
                  <label className='flex items-center gap-1 text-dns-14N-130 text-solid-gray-700'>
                    <span className='whitespace-nowrap'>プレビュー表示</span>
                    <select
                      value={previewStyle}
                      onChange={(e) => setPreviewStyle(e.target.value as PreviewStyle)}
                      className='rounded-4 border border-solid-gray-300 bg-white px-2 py-1 text-dns-14N-130'
                      title='プレビューの見出し・表スタイル（表示専用）'
                    >
                      {PREVIEW_STYLE_OPTIONS.map((o) => (
                        <option key={o.value} value={o.value}>
                          {o.label}
                        </option>
                      ))}
                    </select>
                  </label>
                )}
                {isMarkdown && (
                  <div className='flex items-center gap-0.5 rounded-4 border border-solid-gray-300 p-0.5'>
                    {viewBtn('split', '分割', <PiColumns className='size-4' />)}
                    {viewBtn('edit', '編集', <PiPencilSimple className='size-4' />)}
                    {viewBtn('preview', 'プレビュー', <PiEye className='size-4' />)}
                  </div>
                )}
                <Button
                  type='button'
                  variant='solid-fill'
                  size='sm'
                  disabled={!isEditable || !isDirty || actions.submitting}
                  onClick={onSave}
                  title='保存（Ctrl+S）'
                >
                  <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                    <PiFloppyDisk className='size-4' />
                    保存
                  </span>
                </Button>
              </span>
            </div>

            {fileLoading && (
              <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                読み込み中…
              </div>
            )}

            {!fileLoading && selected == null && (
              <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                「ファイル管理」から編集するファイルを選択してください。
              </div>
            )}

            {!fileLoading && selected != null && !isEditable && (
              <div className='flex min-h-0 flex-1 flex-col gap-3 overflow-auto rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
                <p>
                  {selected.kind === 'excel'
                    ? 'Excel ファイル（情報化企画書 / 全般的事項）はエディタでは編集しません。'
                    : selected.kind === 'image'
                      ? '画像はエディタでは編集できません（プレビューのみ）。'
                      : 'このファイル形式はエディタでの編集に対応していません。'}
                </p>
                {selected.kind === 'image' && binaryUrl && (
                  <div className='flex justify-center rounded-8 border border-solid-gray-200 bg-white p-4'>
                    <img
                      src={binaryUrl}
                      alt={baseName(selected.rel_path)}
                      className='max-h-full max-w-full object-contain'
                    />
                  </div>
                )}
                {binaryUrl && (
                  <div>
                    <Button
                      type='button'
                      variant='outline'
                      size='sm'
                      onClick={() => triggerDownload(binaryUrl, baseName(selected.rel_path))}
                    >
                      ダウンロード
                    </Button>
                  </div>
                )}
              </div>
            )}

            {!fileLoading && selected != null && isEditable && (
              <div
                data-color-mode='light'
                className='grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)] gap-3'
                style={{
                  gridTemplateColumns:
                    isMarkdown && viewMode === 'split'
                      ? 'minmax(0,1fr) minmax(0,1fr)'
                      : 'minmax(0,1fr)',
                }}
              >
                {(!isMarkdown || viewMode !== 'preview') && (
                  <div
                    ref={editorWrapRef}
                    className='pte-md h-full overflow-hidden rounded-8 border border-solid-gray-300'
                  >
                    <MDEditor
                      value={draft}
                      onChange={(v) => setDraft(v ?? '')}
                      preview='edit'
                      height='100%'
                      visibleDragbar={false}
                      commands={editorCommands}
                      extraCommands={editorExtraCommands}
                    />
                  </div>
                )}
                {isMarkdown && viewMode !== 'edit' && (
                  <div
                    ref={previewRef}
                    className='h-full overflow-auto rounded-8 border border-solid-gray-300 bg-white p-4'
                  >
                    <Markdown className={previewStyleClass(previewStyle)}>{previewSource}</Markdown>
                  </div>
                )}
              </div>
            )}
          </div>
        )}

        {activeTab === EXPORT_TAB && !project && (
          <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-std-16N-170 text-solid-gray-600'>
            「プロジェクト選択」タブからプロジェクトを開いてください。
          </div>
        )}

        {activeTab === EXPORT_TAB && project && (
          <CompositionEditor key={project.id} projectId={project.id} />
        )}
      </div>

      <CustomDialog isOpen={helpOpen} onClose={() => setHelpOpen(false)}>
        <CustomDialogPanel className='max-w-xl'>
          <CustomDialogHeader hasClose onClose={() => setHelpOpen(false)}>
            使い方
          </CustomDialogHeader>
          <CustomDialogBody>
            {howToUse ? (
              <ExAppUsageMarkdownRenderer content={howToUse} size='sm' />
            ) : (
              <div className='flex flex-col gap-2 text-std-16N-170 text-solid-gray-700'>
                <p>・「プロジェクト選択」で対象を選びます。</p>
                <p>・ファイル管理から Markdown を作成・アップロード・編集・保存できます。</p>
                <p>・「書き出し・統合」で章を並べ、Word / HTML などへ出力します。</p>
              </div>
            )}
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>

      <FileManagerModal
        open={fileModalOpen}
        onClose={() => setFileModalOpen(false)}
        tree={tree}
        selectedPath={selectedPath}
        busy={actions.submitting}
        onOpen={openFile}
        onNew={onNewFile}
        onUpload={onUpload}
        onRename={onRenamePath}
        onDuplicate={onDuplicatePath}
        onDelete={onDeletePath}
      />

      {/* 画像挿入用の隠しファイル入力（ツールバーの画像ボタンから呼ぶ）。 */}
      <input
        ref={imageInputRef}
        type='file'
        accept='image/*'
        className='sr-only'
        onChange={(e) => {
          onImagePicked(e.target.files);
          if (imageInputRef.current) imageInputRef.current.value = '';
        }}
      />

      {/* 画像挿入モーダル（プロジェクト内の画像から選択 / 新規アップロード）。 */}
      <CustomDialog isOpen={imagePickerOpen} onClose={() => setImagePickerOpen(false)}>
        <CustomDialogPanel className='max-w-2xl'>
          <CustomDialogHeader hasClose onClose={() => setImagePickerOpen(false)}>
            <span className='inline-flex items-center gap-2'>
              <PiImage className='size-5' />
              画像を挿入
            </span>
          </CustomDialogHeader>
          <CustomDialogBody>
            <div className='flex flex-col gap-4'>
              <div className='flex flex-wrap items-center justify-between gap-2'>
                <p className='text-dns-14N-130 text-solid-gray-600'>
                  プロジェクト内の画像を選ぶか、新しい画像をアップロードして挿入します。
                </p>
                <Button type='button' variant='outline' size='sm' onClick={onInsertImageClick}>
                  <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                    <PiUploadSimple className='size-4' />
                    新しい画像をアップロード
                  </span>
                </Button>
              </div>

              {projectImages.length === 0 ? (
                <div className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 p-6 text-center text-std-16N-170 text-solid-gray-600'>
                  プロジェクト内に画像がありません。「新しい画像をアップロード」から追加してください。
                </div>
              ) : (
                <ul className='grid max-h-[60dvh] grid-cols-2 gap-3 overflow-y-auto sm:grid-cols-3'>
                  {projectImages.map((f) => (
                    <li key={f.id}>
                      <button
                        type='button'
                        onClick={() => onInsertExistingImage(f)}
                        title={`挿入: ${f.rel_path}`}
                        className='flex w-full flex-col gap-1 rounded-8 border border-solid-gray-300 bg-white p-2 text-left hover:border-blue-700 hover:bg-blue-50'
                      >
                        <span className='flex h-28 items-center justify-center overflow-hidden rounded-4 bg-solid-gray-50'>
                          {imageUrls[f.rel_path] ? (
                            <img
                              src={imageUrls[f.rel_path]}
                              alt={baseName(f.rel_path)}
                              className='max-h-28 max-w-full object-contain'
                            />
                          ) : (
                            <PiImage className='size-8 text-solid-gray-400' />
                          )}
                        </span>
                        <span className='truncate text-dns-14N-130 text-solid-gray-700'>
                          {baseName(f.rel_path)}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>

      {/* AI 図生成モーダル。選択範囲を説明へ転記し、画像化してから挿入する。 */}
      <CustomDialog
        isOpen={diagramOpen}
        onClose={() => (diagramBusy ? undefined : setDiagramOpen(false))}
      >
        <CustomDialogPanel className='max-w-3xl!'>
          <CustomDialogHeader
            hasClose={!diagramBusy}
            onClose={() => (diagramBusy ? undefined : setDiagramOpen(false))}
          >
            <span className='inline-flex items-center gap-2'>
              <PiTreeStructure className='size-6 text-solid-gray-700' />
              AI で図を生成（Mermaid）
            </span>
          </CustomDialogHeader>
          <CustomDialogBody>
            <div className='flex flex-col gap-3'>
              <p className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 px-3 py-2 text-dns-14N-130 text-solid-gray-700'>
                説明から Mermaid
                図を作り、本文へ挿入します。編集画面のプレビューに図として表示され、Word / HTML /
                PowerPoint
                へ書き出すときに画像へ変換して埋め込みます。できた図をこの画面で修正することはできません。
                図を編集したり作り込んだりする場合は
                {isUseCaseEnabled('diagram') ? (
                  <Link to='/diagram' className='mx-1 text-blue-900 underline'>
                    ダイアグラムを生成
                  </Link>
                ) : (
                  <span className='mx-1'>ダイアグラムを生成</span>
                )}
                を使ってください。
              </p>
              <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                図の種類
                <select
                  value={diagramType}
                  disabled={diagramBusy}
                  onChange={(e) => setDiagramType(e.target.value as 'AI' | MermaidDiagramType)}
                  className='rounded-8 border border-solid-gray-300 px-3 py-2 text-std-16N-170'
                >
                  {DIAGRAM_TYPE_OPTIONS.map((o) => (
                    <option key={o.value} value={o.value}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </label>
              <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                図にしたい内容の説明
                <textarea
                  value={diagramDesc}
                  disabled={diagramBusy}
                  onChange={(e) => setDiagramDesc(e.target.value)}
                  rows={6}
                  placeholder='例）調達の申請から契約締結までの承認フローを図にして。差し戻しの分岐も含める。'
                  className='rounded-8 border border-solid-gray-300 px-3 py-2 text-std-16N-170'
                />
                <span className='text-solid-gray-500'>
                  編集画面で範囲を選んでから開くと、その文章がここに入ります。
                </span>
              </label>
              {(diagramStep || diagramPreview) && <DiagramPipeline step={diagramStep ?? 'ready'} />}
              {diagramError && (
                <p className='rounded-8 border border-error-2 bg-error-3 px-3 py-2 text-dns-14N-130 text-error-1'>
                  {diagramError}
                </p>
              )}
              {diagramPreview && (
                <div className='flex flex-col gap-1'>
                  <span className='text-dns-14N-130 text-solid-gray-700'>
                    プレビュー（{diagramPreview.alt}）
                  </span>
                  <div className='max-h-[40dvh] overflow-auto rounded-8 border border-solid-gray-300 bg-white p-3'>
                    <MermaidRenderer code={diagramPreview.code} />
                  </div>
                  <span className='text-dns-14N-130 text-solid-gray-500'>
                    {diagramTargetRef.current.hasSelection
                      ? '選択した文章をこの図に置き換えるか、文章の後ろに図を挿入できます。'
                      : 'この図をカーソル位置へ挿入します。'}
                    挿入後に図の形を直すことはできません。
                  </span>
                </div>
              )}
              <div className='mt-1 flex items-center justify-end gap-2'>
                <Button
                  type='button'
                  variant='outline'
                  size='md'
                  disabled={diagramBusy}
                  onClick={() => setDiagramOpen(false)}
                >
                  キャンセル
                </Button>
                {diagramPreview && !diagramBusy && (
                  <>
                    {diagramTargetRef.current.hasSelection && (
                      <Button
                        type='button'
                        variant='outline'
                        size='md'
                        onClick={() => onInsertDiagram('insert')}
                      >
                        後ろに挿入
                      </Button>
                    )}
                    <Button type='button' variant='outline' size='md' onClick={onGenerateDiagram}>
                      再生成
                    </Button>
                  </>
                )}
                {diagramPreview ? (
                  <Button
                    type='button'
                    variant='solid-fill'
                    size='md'
                    onClick={() =>
                      onInsertDiagram(diagramTargetRef.current.hasSelection ? 'replace' : 'insert')
                    }
                  >
                    <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                      <PiMagicWand className='size-4' />
                      {diagramTargetRef.current.hasSelection ? '選択を置換' : '挿入'}
                    </span>
                  </Button>
                ) : (
                  <LoadingButton
                    type='button'
                    variant='solid-fill'
                    size='md'
                    loading={diagramBusy}
                    disabled={!diagramDesc.trim()}
                    onClick={onGenerateDiagram}
                  >
                    <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                      {!diagramBusy && <PiMagicWand className='size-4' />}
                      {diagramBusy ? '作成中' : '生成'}
                    </span>
                  </LoadingButton>
                )}
              </div>
            </div>
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>

      {/* AI 文書校正（編集アシスト）モーダル。選択部分／本文全体を対象に加筆・要約等。 */}
      <CustomDialog
        isOpen={aiEditOpen}
        onClose={() => (aiEditBusy ? undefined : setAiEditOpen(false))}
      >
        <CustomDialogPanel className='max-w-2xl'>
          <CustomDialogHeader hasClose onClose={() => setAiEditOpen(false)}>
            <span className='inline-flex items-center gap-2'>
              <PiMagicWand className='size-6 text-solid-gray-700' />
              AI文書校正
            </span>
          </CustomDialogHeader>
          <CustomDialogBody>
            <div className='flex flex-col gap-3'>
              <p className='text-dns-14N-130 text-solid-gray-600'>
                対象：
                {aiEditTargetRef.current.hasSelection
                  ? `選択したテキスト（${aiEditTargetRef.current.text.length} 文字）`
                  : '本文全体'}
              </p>
              <div className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                操作
                <div className='flex flex-wrap gap-2'>
                  {AI_EDIT_ACTIONS.map((a) => (
                    <button
                      key={a.value}
                      type='button'
                      disabled={aiEditBusy}
                      onClick={() => setAiEditAction(a.value)}
                      className={`rounded-8 border px-3 py-1.5 text-std-16N-170 ${
                        aiEditAction === a.value
                          ? 'border-blue-600 bg-blue-50 text-blue-800'
                          : 'border-solid-gray-300 text-solid-gray-700 hover:bg-solid-gray-50'
                      }`}
                    >
                      {a.label}
                    </button>
                  ))}
                </div>
              </div>
              <label className='flex flex-col gap-1 text-dns-14N-130 text-solid-gray-700'>
                追加の指示（任意）
                <input
                  type='text'
                  value={aiEditInstruction}
                  disabled={aiEditBusy}
                  onChange={(e) => setAiEditInstruction(e.target.value)}
                  placeholder='例）です・ます調に統一し、専門用語には簡単な補足を付ける'
                  className='rounded-8 border border-solid-gray-300 px-3 py-2 text-std-16N-170'
                />
              </label>
              {aiEditError && (
                <p className='rounded-8 border border-error-2 bg-error-3 px-3 py-2 text-dns-14N-130 text-error-1'>
                  {aiEditError}
                </p>
              )}
              {aiEditResult != null && (
                <div className='flex flex-col gap-1'>
                  <span className='text-dns-14N-130 text-solid-gray-700'>結果（プレビュー）</span>
                  <textarea
                    value={aiEditResult}
                    onChange={(e) => setAiEditResult(e.target.value)}
                    rows={10}
                    className='rounded-8 border border-solid-gray-300 px-3 py-2 font-mono text-std-16N-170'
                  />
                  <span className='text-dns-14N-130 text-solid-gray-500'>
                    そのまま編集してから反映できます。
                  </span>
                </div>
              )}
              <div className='mt-1 flex items-center justify-end gap-2'>
                <Button
                  type='button'
                  variant='outline'
                  size='md'
                  disabled={aiEditBusy}
                  onClick={() => setAiEditOpen(false)}
                >
                  キャンセル
                </Button>
                {aiEditResult != null && (
                  <>
                    <Button
                      type='button'
                      variant='outline'
                      size='md'
                      disabled={aiEditBusy}
                      onClick={() => applyAiEdit('insert')}
                    >
                      後ろに挿入
                    </Button>
                    <Button
                      type='button'
                      variant='outline'
                      size='md'
                      disabled={aiEditBusy}
                      onClick={onRunAiEdit}
                    >
                      再生成
                    </Button>
                  </>
                )}
                <Button
                  type='button'
                  variant='solid-fill'
                  size='md'
                  disabled={aiEditBusy}
                  onClick={aiEditResult == null ? onRunAiEdit : () => applyAiEdit('replace')}
                >
                  <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                    <PiMagicWand className='size-4' />
                    {aiEditBusy
                      ? '処理中…'
                      : aiEditResult == null
                        ? '実行'
                        : aiEditTargetRef.current.hasSelection
                          ? '選択を置換'
                          : '本文を置換'}
                  </span>
                </Button>
              </div>
            </div>
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>

      {/* ヒアリングシート → 章別 Markdown 生成モーダル（テーマ選択 → 入力）。 */}
      <CustomDialog
        isOpen={generateOpen}
        onClose={() => (generation.phase === 'running' ? undefined : setGenerateOpen(false))}
      >
        <CustomDialogPanel className='max-w-xl'>
          <CustomDialogHeader
            hasClose={generation.phase !== 'running'}
            onClose={() => (generation.phase === 'running' ? undefined : setGenerateOpen(false))}
          >
            <span className='inline-flex items-center gap-2'>
              <PiTable className='size-6 text-solid-gray-700' />
              ヒアリングシートから生成
            </span>
          </CustomDialogHeader>
          <CustomDialogBody>
            <div className='flex flex-col gap-3'>
              {config?.generate_configured === false && (
                <p className='rounded-8 border border-amber-300 bg-amber-50 px-3 py-2 text-dns-14N-130 text-solid-gray-800'>
                  文書生成 API が未設定です。管理者に設定を依頼してください。
                </p>
              )}

              {generateStep === 'theme' && (
                <>
                  <p className='text-dns-14N-130 text-solid-gray-600'>
                    生成する文書のテーマを選択してください。テーマごとに、必要なヒアリングシートと呼び出す生成
                    API が異なります。
                  </p>
                  {generateThemes.length === 0 ? (
                    <p className='rounded-8 border border-solid-gray-300 bg-solid-gray-50 px-3 py-3 text-dns-14N-130 text-solid-gray-600'>
                      利用可能なテーマがありません。管理者にテーマ設定（EDITOR_GENERATE_THEMES）を依頼してください。
                    </p>
                  ) : (
                    <ul className='flex flex-col gap-2'>
                      {generateThemes.map((t) => (
                        <li key={t.id}>
                          <button
                            type='button'
                            disabled={t.configured === false}
                            onClick={() => onPickTheme(t)}
                            className='flex w-full flex-col items-start gap-0.5 rounded-8 border border-solid-gray-300 bg-white px-3 py-2 text-left hover:border-blue-400 hover:bg-blue-50 disabled:cursor-not-allowed disabled:opacity-50'
                          >
                            <span className='inline-flex items-center gap-2 text-std-16B-150 text-solid-gray-900'>
                              <PiFileText className='size-4 text-solid-gray-600' />
                              {t.label}
                              {t.configured === false && (
                                <span className='rounded-full bg-amber-100 px-2 py-0.5 text-dns-14N-130 text-amber-800'>
                                  API 未設定
                                </span>
                              )}
                            </span>
                            {t.description && (
                              <span className='text-dns-14N-130 text-solid-gray-600'>
                                {t.description}
                              </span>
                            )}
                            <span className='text-dns-14N-130 text-solid-gray-500'>
                              必要なシート: {t.inputs.map((i) => i.label).join(' / ') || '—'}
                            </span>
                          </button>
                        </li>
                      ))}
                    </ul>
                  )}
                  <div className='mt-1 flex items-center justify-end'>
                    <Button
                      type='button'
                      variant='outline'
                      size='md'
                      onClick={() => setGenerateOpen(false)}
                    >
                      キャンセル
                    </Button>
                  </div>
                </>
              )}

              {generateStep === 'inputs' && selectedTheme && (
                <>
                  <div className='flex flex-wrap items-center gap-2 text-dns-14N-130'>
                    <span className='rounded-full bg-blue-100 px-2 py-0.5 text-blue-900'>
                      {selectedTheme.label}
                    </span>
                    {selectedTheme.description && (
                      <span className='text-solid-gray-600'>{selectedTheme.description}</span>
                    )}
                  </div>
                  <p className='text-dns-14N-130 text-solid-gray-600'>
                    必要なヒアリングシートをアップロードすると、章別の Markdown
                    を生成し、このプロジェクトへ取り込みます。
                  </p>
                  {selectedTheme.inputs.map((spec) => {
                    const picked = inputFiles[spec.key];
                    const busy = generation.phase === 'running';
                    return (
                      <div key={spec.key} className='flex flex-col gap-1'>
                        <span className='text-dns-14N-130 text-solid-gray-700'>{spec.label}</span>
                        <div className='flex items-center gap-2'>
                          <label
                            className={
                              busy
                                ? 'inline-flex cursor-not-allowed items-center gap-1 rounded-8 border border-solid-gray-300 bg-solid-gray-50 px-3 py-1.5 text-dns-14N-130 text-solid-gray-400'
                                : 'inline-flex cursor-pointer items-center gap-1 rounded-8 border border-solid-gray-300 bg-white px-3 py-1.5 text-dns-14N-130 text-solid-gray-800 hover:bg-solid-gray-50'
                            }
                          >
                            <PiUploadSimple className='size-4' />
                            ファイルを選択
                            <input
                              type='file'
                              accept={spec.accept || '.xlsx'}
                              className='sr-only'
                              disabled={busy}
                              onChange={(e) => {
                                const f = e.target.files?.[0] ?? null;
                                setInputFiles((prev) => ({ ...prev, [spec.key]: f }));
                                setGeneration({ phase: 'idle' });
                              }}
                            />
                          </label>
                          <span className='min-w-0 truncate text-dns-14N-130 text-solid-gray-500'>
                            {picked ? picked.name : '未選択'}
                          </span>
                        </div>
                        {spec.template && (
                          <button
                            type='button'
                            onClick={() => onDownloadTemplate(spec.key)}
                            disabled={actions.submitting}
                            className='inline-flex w-fit items-center gap-1 text-dns-14N-130 text-blue-700 underline-offset-2 hover:underline disabled:text-solid-gray-400'
                            title='この入力の様式（ヒアリングシート）をダウンロード'
                          >
                            <PiDownloadSimple className='size-4' />
                            様式をダウンロード
                          </button>
                        )}
                      </div>
                    );
                  })}
                  {generation.phase === 'running' && (
                    <WaitingPicturePanel
                      src={genWaitingSrc}
                      label='生成中です。しばらくお待ちください…'
                      progress={generation.progress}
                    />
                  )}
                  {generation.phase === 'error' && (
                    <p className='rounded-8 border border-error-2 bg-error-3 px-3 py-2 text-dns-14N-130 text-error-1'>
                      {generation.message}
                    </p>
                  )}
                  {generation.phase === 'done' && (
                    <div className='rounded-8 border border-blue-300 bg-blue-50 px-3 py-2 text-dns-14N-130 text-solid-gray-800'>
                      {generation.files.length}件のファイルを取り込みました。
                      {generation.files.length > 0 && (
                        <ul className='mt-1 list-disc pl-5'>
                          {generation.files.map((p) => (
                            <li key={p}>{p}</li>
                          ))}
                        </ul>
                      )}
                      <p className='mt-1 text-solid-gray-600'>
                        「ファイル管理」から開いて編集できます。
                      </p>
                    </div>
                  )}
                  <div className='mt-1 flex items-center justify-between gap-2'>
                    <Button
                      type='button'
                      variant='outline'
                      size='md'
                      disabled={generation.phase === 'running'}
                      onClick={() => setGenerateStep('theme')}
                    >
                      戻る
                    </Button>
                    <div className='flex items-center gap-2'>
                      <Button
                        type='button'
                        variant='outline'
                        size='md'
                        disabled={generation.phase === 'running'}
                        onClick={() => setGenerateOpen(false)}
                      >
                        {generation.phase === 'done' ? '閉じる' : 'キャンセル'}
                      </Button>
                      <LoadingButton
                        type='button'
                        variant='solid-fill'
                        size='md'
                        loading={generation.phase === 'running'}
                        disabled={
                          selectedTheme.configured === false ||
                          !allInputsSelected ||
                          generation.phase === 'done'
                        }
                        onClick={onStartGenerate}
                      >
                        <span className='inline-flex items-center gap-1 whitespace-nowrap'>
                          {generation.phase !== 'running' && <PiMagicWand className='size-4' />}
                          {generation.phase === 'running'
                            ? '生成中…'
                            : generation.phase === 'done'
                              ? '取り込み済み'
                              : '生成して取り込み'}
                        </span>
                      </LoadingButton>
                    </div>
                  </div>
                </>
              )}
            </div>
          </CustomDialogBody>
        </CustomDialogPanel>
      </CustomDialog>
    </LayoutBody>
  );
};
