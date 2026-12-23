import type { RouteObject } from 'react-router';
import { Navigate } from 'react-router';
import { ChatPage } from '@/features/chat/ChatPage';
import { ChatHistoryPage } from '@/features/chat-history/ChatHistoryPage';
import { DiagramWorkspacePage } from '@/features/diagram-workspace/DiagramWorkspacePage';
import { ExAppPage } from '@/features/exapp/ExAppPage';
import { ExAppsPage } from '@/features/exapps/ExAppsPage';
import { GenerateDiagramPage } from '@/features/generate-diagram/GenerateDiagramPage';
import { GenerateImagePage } from '@/features/generate-image/GenerateImagePage';
import { GenerateTextPage } from '@/features/generate-text/GenerateTextPage';
import { LandingPage } from '@/features/landing/LandingPage';
import { TeamAppCopyPage } from '@/features/team-apps/copy/TeamAppCopyPage';
import { TeamAppCreatePage } from '@/features/team-apps/create/TeamAppCreatePage';
import { TeamAppEditPage } from '@/features/team-apps/edit/TeamAppEditPage';
import { TeamAppsPage } from '@/features/team-apps/TeamAppsPage';
import { TeamMemberCreatePage } from '@/features/team-members/create/TeamMemberCreatePage';
import { TeamMemberEditPage } from '@/features/team-members/edit/TeamMemberEditPage';
import { TeamMembersPage } from '@/features/team-members/TeamMembersPage';
import { TeamCreatePage } from '@/features/teams/create/TeamCreatePage';
import { TeamEditPage } from '@/features/teams/edit/TeamEditPage';
import { TeamsPage } from '@/features/teams/TeamsPage';
import { TranslatePage } from '@/features/translate/TranslatePage';
import { WHISPER_EXAPP_PATH } from '@/layout/navItems';
import { NotFound } from '@/NotFound';
import { AuditLogsPage } from '@/open-genai/admin-audit/AuditLogsPage';
import { ModelPolicyPage } from '@/open-genai/admin-modelpolicy/ModelPolicyPage';
import { NgWordPage } from '@/open-genai/admin-ngword/NgWordPage';
import { UserMgmtPage } from '@/open-genai/admin-usermgmt/UserMgmtPage';
import { BrowserPage } from '@/open-genai/browser/BrowserPage';
import { BrowserWindowPage } from '@/open-genai/browser/BrowserWindowPage';
import { BudgetPage } from '@/open-genai/budget/BudgetPage';
import { CalendarPage } from '@/open-genai/calendar/CalendarPage';
import { MailPage } from '@/open-genai/mail/MailPage';
import { TalkPage } from '@/open-genai/talk/TalkPage';
import { ChoseiEditPage } from '@/open-genai/chosei/ChoseiEditPage';
import { ChoseiEventPage } from '@/open-genai/chosei/ChoseiEventPage';
import { ChoseiPage } from '@/open-genai/chosei/ChoseiPage';
import { DoccheckPage } from '@/open-genai/doccheck/DoccheckPage';
import { DocdiffPage } from '@/open-genai/docdiff/DocdiffPage';
import { HoikuPage } from '@/open-genai/hoiku/HoikuPage';
import { KouyoubunPage } from '@/open-genai/kouyoubun/KouyoubunPage';
import { DocmakerPage } from '@/open-genai/docmaker/DocmakerPage';
import { KnowledgePage } from '@/open-genai/knowledge/KnowledgePage';
import {
  LedgerAccessPage,
  LedgerApiPage,
  LedgerCardPage,
  LedgerExportPage,
  LedgerFieldsPage,
  LedgerHomePage,
  LedgerRowPage,
  LedgerRowsPage,
  LegacyLedgerRowRedirect,
} from '@/open-genai/ledger/LedgerPages';
import { LmsPage } from '@/open-genai/lms/LmsPage';
import { TasklogPage } from '@/open-genai/tasklog/TasklogPage';
import { NotebookPage } from '@/open-genai/notebook/NotebookPage';
import { NoticesPage } from '@/open-genai/notices/NoticesPage';
import { OfficePage } from '@/open-genai/office/OfficePage';
import { PatchformApplicationPage } from '@/open-genai/patchform/PatchformApplicationPage';
import { PatchformApplyPage } from '@/open-genai/patchform/PatchformApplyPage';
import { PatchformDetailPage } from '@/open-genai/patchform/PatchformDetailPage';
import { PatchformEditPage } from '@/open-genai/patchform/PatchformEditPage';
import { PatchformInboxPage } from '@/open-genai/patchform/PatchformInboxPage';
import { PatchformPage } from '@/open-genai/patchform/PatchformPage';
import { PatchformProcedureEditPage } from '@/open-genai/patchform/PatchformProcedureEditPage';
import { PatchformProceduresPage } from '@/open-genai/patchform/PatchformProceduresPage';
import { PatchformWizardPage } from '@/open-genai/patchform/PatchformWizardPage';
import { ProcuretechPage } from '@/open-genai/procuretech/ProcuretechPage';
import { ProcuretechEditorPage } from '@/open-genai/procuretech-editor/ProcuretechEditorPage';
import { PromptTemplatesPage } from '@/open-genai/prompt-templates/PromptTemplatesPage';
import { RecommendedAppsPage } from '@/open-genai/recommended-apps/RecommendedAppsPage';
import { SengokuPage } from '@/open-genai/sengoku/SengokuPage';
import { SettingsPage } from '@/open-genai/settings/SettingsPage';
import { SshPage } from '@/open-genai/ssh/SshPage';
import { TenantsPage } from '@/open-genai/tenants/TenantsPage';
import { WorldmonitorPage } from '@/open-genai/worldmonitor/WorldmonitorPage';
import { ApiRequestDataFormatPage } from '@/pages/ApiRequestDataFormat';
import { isUseCaseEnabled } from '@/utils/isUseCaseEnabled';
import { Layout } from './layout/Layout';
import { AuthErrorPage } from './pages/AuthErrorPage';
import { SignedOutPage } from './pages/SignedOutPage';

export const createRoutes = (): RouteObject[] => {
  const optionalUseCaseRoutes: Array<RouteObject[] | null> = [
    isUseCaseEnabled('generate')
      ? [
          { path: 'generate', element: <GenerateTextPage /> },
          { path: 'generate/:chatId', element: <GenerateTextPage /> },
        ]
      : null,
    isUseCaseEnabled('translate')
      ? [
          { path: 'translate', element: <TranslatePage /> },
          { path: 'translate/:chatId', element: <TranslatePage /> },
        ]
      : null,
    isUseCaseEnabled('image')
      ? [
          { path: 'image', element: <GenerateImagePage /> },
          { path: 'image/:chatId', element: <GenerateImagePage /> },
        ]
      : null,
    isUseCaseEnabled('diagram')
      ? [
          { path: 'diagram', element: <DiagramWorkspacePage /> },
          { path: 'diagram/:chatId', element: <GenerateDiagramPage /> },
        ]
      : null,
  ];

  const children: RouteObject[] = [
    { index: true, element: <LandingPage /> },
    { path: 'apps', element: <ExAppsPage /> },
    // ナレッジ管理 専用ページ。旧 exApp（タグ/登録/管理）は /knowledge へ集約しリダイレクト。
    // ナレッジ検索（rag）は従来どおり汎用 exApp を維持する。
    { path: 'knowledge', element: <KnowledgePage /> },
    { path: 'apps/:teamId/rag-tags', element: <Navigate to='/knowledge' replace /> },
    { path: 'apps/:teamId/rag-register', element: <Navigate to='/knowledge' replace /> },
    { path: 'apps/:teamId/rag-maintain', element: <Navigate to='/knowledge' replace /> },
    // プロンプトテンプレートは専用ページへ。旧 exApp URL（/apps/:teamId/prompt）は
    // リダイレクトする（ピン留め・ブックマーク・履歴リンクの互換のため）。
    { path: 'prompts', element: <PromptTemplatesPage /> },
    { path: 'apps/:teamId/prompt', element: <Navigate to='/prompts' replace /> },
    // 日程調整は専用ページへ（Compose profiles: ["chosei"]）。
    { path: 'chosei', element: <ChoseiPage /> },
    { path: 'chosei/events/:eventId', element: <ChoseiEventPage /> },
    { path: 'chosei/events/:eventId/edit', element: <ChoseiEditPage /> },
    { path: 'apps/:teamId/chosei', element: <Navigate to='/chosei' replace /> },
    { path: 'lms', element: <LmsPage /> },
    { path: 'apps/:teamId/lms', element: <Navigate to='/lms' replace /> },
    { path: 'tasklog', element: <TasklogPage /> },
    { path: 'apps/:teamId/tasklog', element: <Navigate to='/tasklog' replace /> },
    { path: 'nishukan', element: <Navigate to='/tasklog?view=timebox' replace /> },
    { path: 'jigyo', element: <Navigate to='/nishukan' replace /> },
    { path: 'apps/:teamId/nishukan', element: <Navigate to='/nishukan' replace /> },
    { path: 'apps/:teamId/jigyo', element: <Navigate to='/nishukan' replace /> },
    // 書類領域分割チェックは専用ページへ（Compose profiles: ["doccheck"]）。
    { path: 'doccheck', element: <DoccheckPage /> },
    { path: 'apps/:teamId/doccheck', element: <Navigate to='/doccheck' replace /> },
    { path: 'docdiff', element: <DocdiffPage /> },
    { path: 'apps/:teamId/docdiff', element: <Navigate to='/docdiff' replace /> },
    { path: 'hoiku', element: <HoikuPage /> },
    { path: 'apps/:teamId/hoiku', element: <Navigate to='/hoiku' replace /> },
    { path: 'kouyoubun', element: <KouyoubunPage /> },
    { path: 'apps/:teamId/kouyoubun', element: <Navigate to='/kouyoubun' replace /> },
    // マイ手続き（docmaker）は独立アプリの専用ページへ（patchform-app を共有）。
    { path: 'docmaker', element: <DocmakerPage /> },
    { path: 'apps/:teamId/docmaker', element: <Navigate to='/docmaker' replace /> },
    // 情報化企画書ナビは専用ページへ（Compose profiles: ["procuretech-navigator"]）。
    { path: 'procuretech-navigator', element: <ProcuretechPage /> },
    { path: 'procuretech', element: <Navigate to='/procuretech-navigator' replace /> },
    {
      path: 'apps/:teamId/procuretech-navigator',
      element: <Navigate to='/procuretech-navigator' replace />,
    },
    { path: 'apps/:teamId/procuretech', element: <Navigate to='/procuretech-navigator' replace /> },
    // Markdown エディタ（標準起動）。
    { path: 'procuretech-editor', element: <ProcuretechEditorPage /> },
    {
      path: 'apps/:teamId/procuretech-editor',
      element: <Navigate to='/procuretech-editor' replace />,
    },
    // ノートブック（notebook-app）。旧 URL はリダイレクト。
    { path: 'notebook', element: <NotebookPage /> },
    { path: 'hearing-sheet', element: <Navigate to='/notebook' replace /> },
    { path: 'procuretech-hearing', element: <Navigate to='/notebook' replace /> },
    {
      path: 'apps/:teamId/notebook',
      element: <Navigate to='/notebook' replace />,
    },
    {
      path: 'apps/:teamId/hearing-sheet',
      element: <Navigate to='/notebook' replace />,
    },
    {
      path: 'apps/:teamId/procuretech-hearing',
      element: <Navigate to='/notebook' replace />,
    },
    // Web SSH（Compose profiles: ["ssh"]）。
    { path: 'ssh', element: <SshPage /> },
    { path: 'apps/:teamId/ssh', element: <Navigate to='/ssh' replace /> },
    // Web ブラウザ（Compose profiles: ["browser"]）。本体は /browser/window。
    { path: 'browser', element: <BrowserPage /> },
    { path: 'browser/window', element: <BrowserWindowPage /> },
    { path: 'apps/:teamId/browser', element: <Navigate to='/browser' replace /> },
    // ワールドモニター（Compose profiles: ["worldmonitor"]）。
    { path: 'worldmonitor', element: <WorldmonitorPage /> },
    { path: 'apps/:teamId/worldmonitor', element: <Navigate to='/worldmonitor' replace /> },
    // オフィス（Compose profiles: ["office"]）。文書・表計算・スライド。
    { path: 'office/word', element: <OfficePage appId='office-word' /> },
    { path: 'office/excel', element: <OfficePage appId='office-excel' /> },
    { path: 'office/powerpoint', element: <OfficePage appId='office-powerpoint' /> },
    { path: 'office', element: <Navigate to='/office/word' replace /> },
    { path: 'apps/:teamId/office', element: <Navigate to='/office/word' replace /> },
    { path: 'apps/:teamId/office-word', element: <Navigate to='/office/word' replace /> },
    { path: 'apps/:teamId/office-excel', element: <Navigate to='/office/excel' replace /> },
    {
      path: 'apps/:teamId/office-powerpoint',
      element: <Navigate to='/office/powerpoint' replace />,
    },
    // 自治体予算（Compose profiles: ["budget"]）。
    { path: 'budget', element: <BudgetPage /> },
    { path: 'apps/:teamId/budget', element: <Navigate to='/budget' replace /> },
    // メール（Compose profiles: ["mail"]）。
    { path: 'mail', element: <MailPage /> },
    { path: 'apps/:teamId/mail', element: <Navigate to='/mail' replace /> },
    { path: 'talk', element: <TalkPage /> },
    { path: 'apps/:teamId/talk', element: <Navigate to='/talk' replace /> },
    // カレンダー（Compose profiles: ["calendar"]）。
    { path: 'calendar', element: <CalendarPage /> },
    { path: 'apps/:teamId/calendar', element: <Navigate to='/calendar' replace /> },
    { path: 'ledger', element: <LedgerHomePage /> },
    { path: 'ledger/rows/:rowId', element: <LedgerRowPage /> },
    { path: 'ledger/:ledgerId/access', element: <LedgerAccessPage /> },
    { path: 'ledger/:ledgerId/fields', element: <LedgerFieldsPage /> },
    { path: 'ledger/:ledgerId/export', element: <LedgerExportPage /> },
    { path: 'ledger/:ledgerId/api', element: <LedgerApiPage /> },
    { path: 'ledger/:ledgerId/card/:rowId', element: <LedgerCardPage /> },
    { path: 'ledger/:ledgerId/card', element: <LedgerCardPage /> },
    { path: 'ledger/:ledgerId', element: <LedgerRowsPage /> },
    { path: 'apps/:teamId/ledger', element: <Navigate to='/ledger' replace /> },
    // 戦国国取り（お遊び・Compose profiles: ["sengoku"]）。
    { path: 'sengoku', element: <SengokuPage /> },
    { path: 'apps/:teamId/sengoku', element: <Navigate to='/sengoku' replace /> },
    // 旧 URL 互換：フォーム配下の「マイ手続き」は docmaker へ寄せる。
    { path: 'patchform/my', element: <Navigate to='/docmaker' replace /> },
    // フォームは専用ページへ（Compose profiles: ["patchform"]）。
    { path: 'patchform', element: <PatchformPage /> },
    { path: 'patchform/inbox', element: <PatchformInboxPage /> },
    { path: 'patchform/ledger', element: <Navigate to='/ledger' replace /> },
    { path: 'patchform/ledger/procedure/:procedureId', element: <Navigate to='/ledger' replace /> },
    { path: 'patchform/ledger/:rowId', element: <LegacyLedgerRowRedirect /> },
    { path: 'patchform/inbox/:procedureId', element: <PatchformInboxPage /> },
    { path: 'patchform/procedures', element: <PatchformProceduresPage /> },
    { path: 'patchform/procedures/:procedureId', element: <PatchformProcedureEditPage /> },
    { path: 'patchform/apply/:procedureId', element: <PatchformApplyPage /> },
    { path: 'patchform/apply/:procedureId/wizard', element: <PatchformWizardPage /> },
    { path: 'patchform/applications/:applicationId', element: <PatchformApplicationPage /> },
    { path: 'patchform/:formId', element: <PatchformDetailPage /> },
    { path: 'patchform/:formId/edit', element: <PatchformEditPage /> },
    { path: 'apps/:teamId/patchform', element: <Navigate to='/patchform' replace /> },
    // 監査ログは管理者限定の専用ページへ。旧 exApp URL（/apps/:teamId/audit）は
    // リダイレクトする（ピン留め・ブックマーク・履歴リンクの互換のため）。
    { path: 'admin/audit', element: <AuditLogsPage /> },
    { path: 'apps/:teamId/audit', element: <Navigate to='/admin/audit' replace /> },
    // 利用者一括管理も管理者限定の専用ページへ。旧 exApp URL（/apps/:teamId/usermgmt）は
    // リダイレクトする（ピン留め・ブックマーク・履歴リンクの互換のため）。
    { path: 'admin/users', element: <UserMgmtPage /> },
    { path: 'apps/:teamId/usermgmt', element: <Navigate to='/admin/users' replace /> },
    // モデル利用制御・入力制限も管理者限定の専用ページへ。旧 exApp URL はリダイレクトする。
    { path: 'admin/model-policy', element: <ModelPolicyPage /> },
    { path: 'apps/:teamId/modelpolicy', element: <Navigate to='/admin/model-policy' replace /> },
    { path: 'admin/ngword', element: <NgWordPage /> },
    { path: 'apps/:teamId/ngword', element: <Navigate to='/admin/ngword' replace /> },
    { path: 'shimen', element: <Navigate to='/' replace /> },
    { path: 'apps/:teamId/shimen', element: <Navigate to='/' replace /> },
    { path: 'apps/:teamId/:exAppId', element: <ExAppPage /> },
    { path: 'chat', element: <ChatPage /> },
    { path: 'chat/:chatId', element: <ChatPage /> },
    { path: 'history', element: <ChatHistoryPage /> },
    // 本人のアカウント設定（表示名・パスワード変更）。
    { path: 'settings', element: <SettingsPage /> },
    { path: 'notices', element: <NoticesPage /> },
    { path: 'tenants', element: <TenantsPage /> },
    { path: 'admin/recommended', element: <RecommendedAppsPage /> },
    ...optionalUseCaseRoutes.flatMap((routes) => routes ?? []),
    // 源内 /transcribe は Amazon Transcribe 前提。Open GENAI は Whisper exApp へ誘導する。
    { path: 'transcribe', element: <Navigate to={WHISPER_EXAPP_PATH} replace /> },
    { path: 'teams', element: <TeamsPage /> },
    { path: 'teams/create', element: <TeamCreatePage /> },
    { path: 'teams/:teamId/edit', element: <TeamEditPage /> },
    { path: 'teams/:teamId/members', element: <TeamMembersPage /> },
    { path: 'teams/:teamId/members/create', element: <TeamMemberCreatePage /> },
    { path: 'teams/:teamId/members/:userId/edit', element: <TeamMemberEditPage /> },
    { path: 'teams/:teamId/apps', element: <TeamAppsPage /> },
    { path: 'teams/:teamId/apps/create', element: <TeamAppCreatePage /> },
    { path: 'teams/:teamId/apps/:appId/edit', element: <TeamAppEditPage /> },
    { path: 'teams/:teamId/apps/:appId/copy', element: <TeamAppCopyPage /> },
    { path: 'docs/api-request-data-format', element: <ApiRequestDataFormatPage /> },
    { path: '*', element: <NotFound /> },
  ];

  return [
    { path: '/signed-out', element: <SignedOutPage /> },
    { path: '/auth-error', element: <AuthErrorPage /> },
    { path: '/', element: <Layout />, children },
  ];
};
