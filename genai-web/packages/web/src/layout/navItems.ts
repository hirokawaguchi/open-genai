import { useMemo } from 'react';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { useExAppCatalog } from '@/features/exapps/hooks/useExAppCatalog';
import { isCatalogListed } from '@/features/exapps/utils/builtinExApp';
import type { PinnedAppItem } from '@/open-genai/app-pins/types';
import { useImageAvailable } from '@/open-genai/image-health/useImageAvailable';
import { OFFICE_APPS, officeAppById } from '@/open-genai/office/kinds';
import { ALWAYS_ON_OFFICIAL_APP_IDS } from '@/open-genai/official-apps/runtime';
import { useOfficialAppRuntime } from '@/open-genai/official-apps/useOfficialAppRuntime';
import {
  useBrowserAvailable,
  useBudgetAvailable,
  useMailAvailable,
  useTalkAvailable,
  useCalendarAvailable,
  useDoccheckAvailable,
  useDocdiffAvailable,
  useHoikuAvailable,
  useKouyoubunAvailable,
  useLedgerAvailable,
  useLmsAvailable,
  useNishukanAvailable,
  useTasklogAvailable,
  useNotebookAvailable,
  useOfficeAvailable,
  usePatchformAvailable,
  useProcuretechAvailable,
  useProcuretechEditorAvailable,
  useSengokuAvailable,
  useSshAvailable,
  useWorldmonitorAvailable,
} from '@/open-genai/optional-app-health/useOptionalAppAvailable';
import { RECOMMENDED_APP_OPTIONS } from '@/open-genai/recommended-apps/recommendedApps';
import { useRecommendedApps } from '@/open-genai/recommended-apps/useRecommendedApps';
import { isUseCaseEnabled } from '@/utils/isUseCaseEnabled';

/** Open GENAI の文字起こしは Amazon Transcribe ではなく Whisper exApp */
export const WHISPER_EXAPP_PATH = `/apps/${COMMON_EXAPPS_TEAM_ID}/whisper`;

/** 共通チームのナレッジ検索 exApp */
export const RAG_EXAPP_ID = 'rag';
export const RAG_EXAPP_PATH = `/apps/${COMMON_EXAPPS_TEAM_ID}/rag`;

/** ナレッジ管理 専用ページ。タグ/登録/管理の各 exApp を集約する。 */
export const KNOWLEDGE_PATH = '/knowledge';

/** ナレッジ管理 専用ページへ集約する（＝リダイレクトする）旧 exApp ID。検索(rag)は除く。 */
export const KNOWLEDGE_EXAPP_IDS = new Set(['rag-tags', 'rag-register', 'rag-maintain']);

/** プロンプトテンプレートは汎用 exApp フォームではなく専用ページで提供する */
export const PROMPT_TEMPLATES_PATH = '/prompts';

/** プロンプトテンプレート exApp の識別子（専用ページへ振り替える対象） */
export const PROMPT_EXAPP_ID = 'prompt';

/** 日程調整は汎用 exApp フォームではなく専用ページで提供する */
export const CHOSEI_PATH = '/chosei';

/** 日程調整 exApp の識別子（専用ページへ振り替える対象） */
export const CHOSEI_EXAPP_ID = 'chosei';

/** 書類領域分割チェックは汎用 exApp フォームではなく専用ページで提供する */
export const DOCCHECK_PATH = '/doccheck';

/** 書類読取とチェック exApp の識別子（専用ページへ振り替える対象） */
export const DOCCHECK_EXAPP_ID = 'doccheck';

/** 文書比較は汎用 exApp フォームではなく専用ページで提供する */
export const DOC_DIFF_PATH = '/docdiff';

/** 文書比較 exApp の識別子（専用ページへ振り替える対象） */
export const DOC_DIFF_EXAPP_ID = 'docdiff';

/** 保育所入所選考は汎用 exApp フォームではなく専用ページで提供する */
export const HOIKU_PATH = '/hoiku';

/** 保育所入所選考 exApp の識別子（専用ページへ振り替える対象） */
export const HOIKU_EXAPP_ID = 'hoiku';

/** 公用文点検は汎用 exApp フォームではなく専用ページで提供する */
export const KOYOUBUN_PATH = '/kouyoubun';

/** 公用文点検 exApp の識別子（専用ページへ振り替える対象） */
export const KOYOUBUN_EXAPP_ID = 'kouyoubun';

/** フォームは汎用 exApp フォームではなく専用ページで提供する */
export const PATCHFORM_PATH = '/patchform';

/** フォーム exApp の識別子（専用ページへ振り替える対象） */
export const PATCHFORM_EXAPP_ID = 'patchform';

/** 台帳は汎用 exApp フォームではなく専用ページで提供する */
export const LEDGER_PATH = '/ledger';

/** 台帳 exApp の識別子（専用ページへ振り替える対象） */
export const LEDGER_EXAPP_ID = 'ledger';

/** マイ手続きは汎用 exApp フォームではなく専用ページで提供する */
export const DOCMAKER_PATH = '/docmaker';

/** マイ手続き exApp の識別子（専用ページへ振り替える対象） */
export const DOCMAKER_EXAPP_ID = 'docmaker';

/** 情報化企画書ナビは汎用 exApp フォームではなく専用ページで提供する */
export const PROCURETECH_PATH = '/procuretech-navigator';

/** 情報化企画書ナビ exApp の識別子（専用ページへ振り替える対象） */
export const PROCURETECH_EXAPP_ID = 'procuretech-navigator';

/** リネーム前の exApp ID（ピン留め・旧ブックマーク互換） */
export const PROCURETECH_LEGACY_EXAPP_ID = 'procuretech';

/** 情報化企画書エディタは汎用 exApp フォームではなく専用ページで提供する */
export const PROCURETECH_EDITOR_PATH = '/procuretech-editor';

/** 情報化企画書エディタ exApp の識別子（専用ページへ振り替える対象） */
export const PROCURETECH_EDITOR_EXAPP_ID = 'procuretech-editor';

/** ノートブックは汎用 exApp フォームではなく専用ページで提供する */
export const NOTEBOOK_PATH = '/notebook';

/** ノートブック exApp の識別子（専用ページへ振り替える対象） */
export const NOTEBOOK_EXAPP_ID = 'notebook';

/** Web SSH は汎用 exApp フォームではなく専用ページで提供する */
export const SSH_PATH = '/ssh';

/** Web SSH exApp の識別子（専用ページへ振り替える対象） */
export const SSH_EXAPP_ID = 'ssh';

/** Web ブラウザは汎用 exApp フォームではなく専用ページで提供する */
export const BROWSER_PATH = '/browser';

/** Web ブラウザ exApp の識別子（専用ページへ振り替える対象） */
export const BROWSER_EXAPP_ID = 'browser';

/** 文書・表計算・スライドの親パス。旧「オフィス」もここへ寄せる */
export const OFFICE_PATH = '/office/word';

/** ワールドモニターは汎用 exApp フォームではなく専用ページで提供する */
export const WORLDMONITOR_PATH = '/worldmonitor';

/** ワールドモニター exApp の識別子（専用ページへ振り替える対象） */
export const WORLDMONITOR_EXAPP_ID = 'worldmonitor';

/** 自治体予算は汎用 exApp フォームではなく専用ページで提供する */
export const BUDGET_PATH = '/budget';

/** 自治体予算 exApp の識別子（専用ページへ振り替える対象） */
export const BUDGET_EXAPP_ID = 'budget';

/** メールは汎用 exApp フォームではなく専用ページで提供する */
export const MAIL_PATH = '/mail';

/** メール exApp の識別子（専用ページへ振り替える対象） */
export const MAIL_EXAPP_ID = 'mail';

/** トークは汎用 exApp フォームではなく専用ページで提供する */
export const TALK_PATH = '/talk';

/** トーク exApp の識別子（専用ページへ振り替える対象） */
export const TALK_EXAPP_ID = 'talk';

/** カレンダーは汎用 exApp フォームではなく専用ページで提供する */
export const CALENDAR_PATH = '/calendar';

/** カレンダー exApp の識別子（専用ページへ振り替える対象） */
export const CALENDAR_EXAPP_ID = 'calendar';

/** 戦国国取り（お遊び）は汎用 exApp フォームではなく専用ページで提供する */
export const SENGOKU_PATH = '/sengoku';

/** 戦国国取り exApp の識別子（専用ページへ振り替える対象） */
export const SENGOKU_EXAPP_ID = 'sengoku';

/** 二週間の仕事は Tasklog の期枠ビューへ振り替える */
export const NISHUKAN_PATH = '/nishukan';

/** 二週間の仕事 exApp の識別子（期枠ビューへ振り替える対象） */
export const NISHUKAN_EXAPP_ID = 'nishukan';

/** Tasklog は汎用 exApp フォームではなく専用ページで提供する */
export const TASKLOG_PATH = '/tasklog';

/** 期枠ビュー。ナビの「二週間の仕事」はここを開く */
export const TASKLOG_TIMEBOX_PATH = '/tasklog?view=timebox';

/** Tasklog exApp の識別子（専用ページへ振り替える対象） */
export const TASKLOG_EXAPP_ID = 'tasklog';

/** 研修は汎用 exApp フォームではなく専用ページで提供する */
export const LMS_PATH = '/lms';

/** 研修 exApp の識別子（専用ページへ振り替える対象） */
export const LMS_EXAPP_ID = 'lms';

/** 旧ヒアリングシート ID（ピン留めの振り替え用） */
export const NOTEBOOK_LEGACY_EXAPP_ID = 'procuretech-hearing';

/** 監査ログは管理者限定の専用ページで提供する */
export const AUDIT_ADMIN_PATH = '/admin/audit';

/** 監査ログ exApp の識別子（専用ページへ振り替える対象） */
export const AUDIT_EXAPP_ID = 'audit';

/** 利用者一括管理は管理者限定の専用ページで提供する */
export const USERMGMT_ADMIN_PATH = '/admin/users';

/** 利用者一括管理 exApp の識別子（専用ページへ振り替える対象） */
export const USERMGMT_EXAPP_ID = 'usermgmt';

/** モデル利用制御は管理者限定の専用ページで提供する */
export const MODELPOLICY_ADMIN_PATH = '/admin/model-policy';

/** モデル利用制御 exApp の識別子（専用ページへ振り替える対象） */
export const MODELPOLICY_EXAPP_ID = 'modelpolicy';

/** 入力制限（禁止ワード）は管理者限定の専用ページで提供する */
export const NGWORD_ADMIN_PATH = '/admin/ngword';

/** 入力制限 exApp の識別子（専用ページへ振り替える対象） */
export const NGWORD_EXAPP_ID = 'ngword';

export type NavLinkItem = {
  label: string;
  to: string;
  /** チャット新規開始など */
  state?: Record<string, unknown>;
  description?: string;
};

/** おすすめ（組み込みユースケース）リンク。任意起動アプリは health を見て出し分け。 */
export const useRecommendedNavItems = (): NavLinkItem[] => {
  const imageAvailable = useImageAvailable();
  const doccheckAvailable = useDoccheckAvailable();
  const docdiffAvailable = useDocdiffAvailable();
  const hoikuAvailable = useHoikuAvailable();
  const kouyoubunAvailable = useKouyoubunAvailable();
  const patchformAvailable = usePatchformAvailable();
  const ledgerAvailable = useLedgerAvailable();
  const procuretechAvailable = useProcuretechAvailable();
  const procuretechEditorAvailable = useProcuretechEditorAvailable();
  const notebookAvailable = useNotebookAvailable();
  const sshAvailable = useSshAvailable();
  const browserAvailable = useBrowserAvailable();
  const sengokuAvailable = useSengokuAvailable();
  const budgetAvailable = useBudgetAvailable();
  const mailAvailable = useMailAvailable();
  const talkAvailable = useTalkAvailable();
  const calendarAvailable = useCalendarAvailable();
  const officeAvailable = useOfficeAvailable();
  const worldmonitorAvailable = useWorldmonitorAvailable();
  const nishukanAvailable = useNishukanAvailable();
  const tasklogAvailable = useTasklogAvailable();
  const lmsAvailable = useLmsAvailable();
  // 登録済み exApp の表示名・説明は「AIアプリの編集」（レジストリ）の内容に追従させる。
  // 取得前や未登録アプリ（GenU 組み込み・ナレッジ管理）はハードコードの既定値にフォールバック。
  const { apps: registryApps, loaded: catalogLoaded } = useExAppCatalog();
  const { running, loaded: runtimeLoaded } = useOfficialAppRuntime();
  const { allows, exAppIds, isLoading: recommendedLoading } = useRecommendedApps();

  return useMemo(() => {
    const metaById = new Map<string, { name: string; description: string }>();
    for (const a of registryApps || []) {
      if (a?.exAppId && !metaById.has(a.exAppId)) {
        metaById.set(a.exAppId, {
          name: (a.exAppName || '').trim(),
          description: (a.description || '').trim(),
        });
      }
    }
    const nameOf = (id: string, fallback: string) => metaById.get(id)?.name || fallback;
    const descOf = (id: string, fallback: string) => metaById.get(id)?.description || fallback;
    const listed = (id: string) =>
      (ALWAYS_ON_OFFICIAL_APP_IDS.has(id) || !runtimeLoaded || (running?.includes(id) ?? false)) &&
      allows(id) &&
      isCatalogListed(id, registryApps, catalogLoaded);

    const items: NavLinkItem[] = [];

    if (listed('chat')) {
      items.push({
        label: nameOf('chat', 'チャット'),
        to: '/chat',
        state: { shouldReset: false },
        description: descOf('chat', '着想や整理のための壁打ち'),
      });
    }

    if (isUseCaseEnabled('generate') && listed('generate')) {
      items.push({
        label: nameOf('generate', '文章を生成'),
        to: '/generate',
        description: descOf('generate', '手元の情報をもとに文章を作成'),
      });
    }
    if (isUseCaseEnabled('translate') && listed('translate')) {
      items.push({
        label: nameOf('translate', '翻訳'),
        to: '/translate',
        description: descOf('translate', '手元の文章を他の言語に翻訳'),
      });
    }
    if (isUseCaseEnabled('image') && imageAvailable && listed('image')) {
      items.push({
        label: nameOf('image', '画像を生成'),
        to: '/image',
        description: descOf('image', 'プロンプトから資料用の挿絵やイメージ案を作成'),
      });
    }
    if (isUseCaseEnabled('diagram') && listed('diagram')) {
      items.push({
        label: nameOf('diagram', 'ダイアグラムを生成'),
        to: '/diagram',
        description: descOf('diagram', '文章から図の下書きを作り、draw.io で編集して画像にする'),
      });
    }

    if (listed('whisper')) {
      items.push({
        label: nameOf('whisper', '文字起こし'),
        to: WHISPER_EXAPP_PATH,
        description: descOf('whisper', '音声・動画ファイルから文字起こし'),
      });
    }

    if (listed(PROMPT_EXAPP_ID)) {
      items.push({
        label: nameOf(PROMPT_EXAPP_ID, 'プロンプトテンプレート'),
        to: PROMPT_TEMPLATES_PATH,
        description: descOf(PROMPT_EXAPP_ID, '標準／共有テンプレートを選んでチャットへ'),
      });
    }

    if (listed(CHOSEI_EXAPP_ID)) {
      items.push({
        label: nameOf(CHOSEI_EXAPP_ID, '日程調整'),
        to: CHOSEI_PATH,
        description: descOf(
          CHOSEI_EXAPP_ID,
          '庁内・外部参加者向けの日程調整。専用画面で作成・回答・集計できます。',
        ),
      });
    }

    if (doccheckAvailable && listed(DOCCHECK_EXAPP_ID)) {
      items.push({
        label: nameOf(DOCCHECK_EXAPP_ID, '書類読取とチェック'),
        to: DOCCHECK_PATH,
        description: descOf(
          DOCCHECK_EXAPP_ID,
          '申請書類の領域分割 OCR と分散チェック。専用画面で投入・配信・合意形成できます。',
        ),
      });
    }

    if (docdiffAvailable && listed(DOC_DIFF_EXAPP_ID)) {
      items.push({
        label: nameOf(DOC_DIFF_EXAPP_ID, '文書比較'),
        to: DOC_DIFF_PATH,
        description: descOf(
          DOC_DIFF_EXAPP_ID,
          '新旧の文書を並べ、見出し・段落・表などの差分を確認します。',
        ),
      });
    }

    if (hoikuAvailable && listed(HOIKU_EXAPP_ID)) {
      items.push({
        label: nameOf(HOIKU_EXAPP_ID, '保育所入所選考'),
        to: HOIKU_PATH,
        description: descOf(
          HOIKU_EXAPP_ID,
          '申込者データと保育所データから、点数・転園・きょうだい条件を守って入所先を割り当てます。',
        ),
      });
    }

    if (kouyoubunAvailable && listed(KOYOUBUN_EXAPP_ID)) {
      items.push({
        label: nameOf(KOYOUBUN_EXAPP_ID, '公用文点検'),
        to: KOYOUBUN_PATH,
        description: descOf(
          KOYOUBUN_EXAPP_ID,
          '公用文の表記を機械で点検し、一意に決まる直しだけを当てます。',
        ),
      });
    }

    if (ledgerAvailable && listed(LEDGER_EXAPP_ID)) {
      items.push({
        label: nameOf(LEDGER_EXAPP_ID, '台帳'),
        to: LEDGER_PATH,
        description: descOf(
          LEDGER_EXAPP_ID,
          '項目の追加と、追加項目からの提案ができます。',
        ),
      });
    }

    if (patchformAvailable && listed(PATCHFORM_EXAPP_ID)) {
      items.push({
        label: nameOf(PATCHFORM_EXAPP_ID, 'フォーム'),
        to: PATCHFORM_PATH,
        description: descOf(
          PATCHFORM_EXAPP_ID,
          '庁内・外部向けのオンラインフォーム。専用画面で作成・回答・集計できます。',
        ),
      });
    }

    if (procuretechAvailable && listed(PROCURETECH_EXAPP_ID)) {
      items.push({
        label: nameOf(PROCURETECH_EXAPP_ID, '情報化企画書ナビ'),
        to: PROCURETECH_PATH,
        description: descOf(
          PROCURETECH_EXAPP_ID,
          '情報化企画書（Excel）を読み込み、4分野をAIとの対話で整理して各欄へ書き出します。',
        ),
      });
    }

    if (procuretechEditorAvailable && listed(PROCURETECH_EDITOR_EXAPP_ID)) {
      items.push({
        label: nameOf(PROCURETECH_EDITOR_EXAPP_ID, 'Markdown エディタ'),
        to: PROCURETECH_EDITOR_PATH,
        description: descOf(
          PROCURETECH_EDITOR_EXAPP_ID,
          'プロジェクト内の文書（Markdown）を編集・校正し、Word 文書へ統合します。',
        ),
      });
    }

    if (notebookAvailable && listed(NOTEBOOK_EXAPP_ID)) {
      items.push({
        label: nameOf(NOTEBOOK_EXAPP_ID, 'ノートブック'),
        to: NOTEBOOK_PATH,
        description: descOf(
          NOTEBOOK_EXAPP_ID,
          '参考資料を集めて調べ、残したい回答はクリップに置きます。',
        ),
      });
    }

    if (lmsAvailable && listed(LMS_EXAPP_ID)) {
      items.push({
        label: nameOf(LMS_EXAPP_ID, '研修'),
        to: LMS_PATH,
        description: descOf(
          LMS_EXAPP_ID,
          '研修動画とテキストをコースにし、受講と実技認定の記録を残します。',
        ),
      });
    }

    if (tasklogAvailable && listed(TASKLOG_EXAPP_ID)) {
      items.push({
        label: nameOf(TASKLOG_EXAPP_ID, '課題管理'),
        to: TASKLOG_PATH,
        description: descOf(
          TASKLOG_EXAPP_ID,
          '課題を掲げ、ボードとガントで進め、今期の作業としてスプリントに入れます。',
        ),
      });
    } else if (nishukanAvailable && listed(NISHUKAN_EXAPP_ID)) {
      items.push({
        label: nameOf(NISHUKAN_EXAPP_ID, '二週間の仕事'),
        to: NISHUKAN_PATH,
        description: descOf(
          NISHUKAN_EXAPP_ID,
          'チームの仕事を２週間単位で区切り、その中で何をどこまでやるかを管理します。',
        ),
      });
    }

    if (sshAvailable && listed(SSH_EXAPP_ID)) {
      items.push({
        label: nameOf(SSH_EXAPP_ID, 'SSH 端末'),
        to: SSH_PATH,
        description: descOf(
          SSH_EXAPP_ID,
          '管理者が登録した接続先へ、ブラウザから SSH でログインします。',
        ),
      });
    }

    if (browserAvailable && listed(BROWSER_EXAPP_ID)) {
      items.push({
        label: nameOf(BROWSER_EXAPP_ID, 'Web ブラウザ'),
        to: BROWSER_PATH,
        description: descOf(
          BROWSER_EXAPP_ID,
          'コンテナ型のセキュアブラウザです。ファイルの入出力は制御されています。',
        ),
      });
    }

    if (officeAvailable) {
      for (const app of OFFICE_APPS) {
        if (!listed(app.id)) continue;
        items.push({
          label: nameOf(app.id, app.label),
          to: app.path,
          description: descOf(app.id, app.description),
        });
      }
    }

    if (worldmonitorAvailable && listed(WORLDMONITOR_EXAPP_ID)) {
      items.push({
        label: nameOf(WORLDMONITOR_EXAPP_ID, 'ワールドモニター'),
        to: WORLDMONITOR_PATH,
        description: descOf(
          WORLDMONITOR_EXAPP_ID,
          'ニュース、地政学、市場、インフラを一画面の地図で見ます。',
        ),
      });
    }

    if (budgetAvailable && listed(BUDGET_EXAPP_ID)) {
      items.push({
        label: nameOf(BUDGET_EXAPP_ID, '自治体予算'),
        to: BUDGET_PATH,
        description: descOf(
          BUDGET_EXAPP_ID,
          '市区町村の普通会計決算を、歳入から歳出への流れで見ます。',
        ),
      });
    }

    if (mailAvailable && listed(MAIL_EXAPP_ID)) {
      items.push({
        label: nameOf(MAIL_EXAPP_ID, 'メール'),
        to: MAIL_PATH,
        description: descOf(
          MAIL_EXAPP_ID,
          'IMAP でメールを読み、SMTP で送ります。右側のチャットが要約、翻訳、返信案を手伝います。',
        ),
      });
    }

    if (talkAvailable && listed(TALK_EXAPP_ID)) {
      items.push({
        label: nameOf(TALK_EXAPP_ID, 'トーク'),
        to: TALK_PATH,
        description: descOf(
          TALK_EXAPP_ID,
          '部屋を作り、発言とスタンプを残します。エージェントへの指示で日程調整、台帳、課題、ノートを提案できます。',
        ),
      });
    }

    if (calendarAvailable && listed(CALENDAR_EXAPP_ID)) {
      items.push({
        label: nameOf(CALENDAR_EXAPP_ID, 'カレンダー'),
        to: CALENDAR_PATH,
        description: descOf(
          CALENDAR_EXAPP_ID,
          'Google や Outlook の予定と、庁内の日時を重ねて見ます。公開 ICS を普段のカレンダーへ渡せます。',
        ),
      });
    }

    if (sengokuAvailable && listed(SENGOKU_EXAPP_ID)) {
      items.push({
        label: nameOf(SENGOKU_EXAPP_ID, '戦国国取り'),
        to: SENGOKU_PATH,
        description: descOf(
          SENGOKU_EXAPP_ID,
          '戦国時代を題材にしたターン制の国取りシミュレーション。敵対大名は AI が動かします。',
        ),
      });
    }

    if (listed('knowledge')) {
      items.push({
        label: nameOf('knowledge', 'ナレッジ管理'),
        to: KNOWLEDGE_PATH,
        description: descOf(
          'knowledge',
          '共有・所属チームの資料を登録／管理（検索は「ナレッジ検索」）',
        ),
      });
    }

    if (listed(RAG_EXAPP_ID)) {
      items.push({
        label: nameOf(RAG_EXAPP_ID, 'ナレッジ検索'),
        to: RAG_EXAPP_PATH,
        description: descOf(
          RAG_EXAPP_ID,
          '共有ナレッジを検索し、根拠となるドキュメントとともに回答します',
        ),
      });
    }

    const officialRecommended = new Set<string>(RECOMMENDED_APP_OPTIONS.map((opt) => opt.id));
    if (!recommendedLoading && catalogLoaded) {
      for (const id of exAppIds) {
        if (officialRecommended.has(id)) continue;
        const app = (registryApps || []).find(
          (candidate) => candidate?.exAppId === id && candidate.teamId === COMMON_EXAPPS_TEAM_ID,
        );
        if (!app || app.status === 'draft') continue;
        items.push({
          label: (app.exAppName || '').trim() || id,
          to: `/apps/${COMMON_EXAPPS_TEAM_ID}/${id}`,
          description: (app.description || '').trim(),
        });
      }
    }

    return items;
  }, [
    imageAvailable,
    doccheckAvailable,
    docdiffAvailable,
    hoikuAvailable,
    kouyoubunAvailable,
    patchformAvailable,
    ledgerAvailable,
    procuretechAvailable,
    procuretechEditorAvailable,
    notebookAvailable,
    sshAvailable,
    browserAvailable,
    sengokuAvailable,
    budgetAvailable,
    mailAvailable,
    talkAvailable,
    calendarAvailable,
    officeAvailable,
    worldmonitorAvailable,
    nishukanAvailable,
    tasklogAvailable,
    lmsAvailable,
    registryApps,
    catalogLoaded,
    running,
    runtimeLoaded,
    exAppIds,
    recommendedLoading,
  ]);
};

export const ALL_APPS_NAV_ITEM: NavLinkItem = {
  label: 'すべてのAIアプリ',
  to: '/apps',
};

export const pinnedAppHref = (item: PinnedAppItem): string => {
  // タグ管理/ドキュメント登録/ドキュメント管理の各 exApp は専用ページへ集約
  if (!item.app.isDefault && KNOWLEDGE_EXAPP_IDS.has(item.app.value)) {
    return KNOWLEDGE_PATH;
  }
  // プロンプトテンプレートは専用ページへ振り替える（汎用 exApp URL を使わない）
  if (item.app.value === PROMPT_EXAPP_ID) {
    return PROMPT_TEMPLATES_PATH;
  }
  // 日程調整は専用ページへ振り替える
  if (item.app.value === CHOSEI_EXAPP_ID) {
    return CHOSEI_PATH;
  }
  // 書類読取とチェックは専用ページへ振り替える
  if (item.app.value === DOCCHECK_EXAPP_ID) {
    return DOCCHECK_PATH;
  }
  if (item.app.value === DOC_DIFF_EXAPP_ID) {
    return DOC_DIFF_PATH;
  }
  if (item.app.value === HOIKU_EXAPP_ID) {
    return HOIKU_PATH;
  }
  if (item.app.value === KOYOUBUN_EXAPP_ID) {
    return KOYOUBUN_PATH;
  }
  // フォームは専用ページへ振り替える
  if (item.app.value === PATCHFORM_EXAPP_ID) {
    return PATCHFORM_PATH;
  }
  if (item.app.value === LEDGER_EXAPP_ID) {
    return LEDGER_PATH;
  }
  if (item.app.value === DOCMAKER_EXAPP_ID) {
    return DOCMAKER_PATH;
  }
  // 情報化企画書ナビは専用ページへ振り替える（旧 ID も同じページへ）
  if (item.app.value === PROCURETECH_EXAPP_ID || item.app.value === PROCURETECH_LEGACY_EXAPP_ID) {
    return PROCURETECH_PATH;
  }
  // 情報化企画書エディタは専用ページへ振り替える
  if (item.app.value === PROCURETECH_EDITOR_EXAPP_ID) {
    return PROCURETECH_EDITOR_PATH;
  }
  if (item.app.value === NOTEBOOK_EXAPP_ID || item.app.value === NOTEBOOK_LEGACY_EXAPP_ID) {
    return NOTEBOOK_PATH;
  }
  if (item.app.value === SSH_EXAPP_ID) {
    return SSH_PATH;
  }
  if (item.app.value === BROWSER_EXAPP_ID) {
    return BROWSER_PATH;
  }
  // 戦国国取りは専用ページへ振り替える
  if (item.app.value === SENGOKU_EXAPP_ID) {
    return SENGOKU_PATH;
  }
  if (item.app.value === BUDGET_EXAPP_ID) {
    return BUDGET_PATH;
  }
  if (item.app.value === MAIL_EXAPP_ID) {
    return MAIL_PATH;
  }
  if (item.app.value === TALK_EXAPP_ID) {
    return TALK_PATH;
  }
  if (item.app.value === CALENDAR_EXAPP_ID) {
    return CALENDAR_PATH;
  }
  if (item.app.value === WORLDMONITOR_EXAPP_ID) {
    return WORLDMONITOR_PATH;
  }
  if (item.app.value === 'office') {
    return OFFICE_PATH;
  }
  const officeApp = officeAppById(item.app.value);
  if (officeApp) {
    return officeApp.path;
  }
  if (item.app.value === NISHUKAN_EXAPP_ID) {
    return TASKLOG_TIMEBOX_PATH;
  }
  if (item.app.value === TASKLOG_EXAPP_ID) {
    return TASKLOG_PATH;
  }
  if (item.app.value === LMS_EXAPP_ID) {
    return LMS_PATH;
  }
  // 監査ログは管理者限定の専用ページへ振り替える
  if (item.app.value === AUDIT_EXAPP_ID) {
    return AUDIT_ADMIN_PATH;
  }
  // 利用者一括管理も管理者限定の専用ページへ振り替える
  if (item.app.value === USERMGMT_EXAPP_ID) {
    return USERMGMT_ADMIN_PATH;
  }
  // モデル利用制御も管理者限定の専用ページへ振り替える
  if (item.app.value === MODELPOLICY_EXAPP_ID) {
    return MODELPOLICY_ADMIN_PATH;
  }
  // 入力制限（禁止ワード）も管理者限定の専用ページへ振り替える
  if (item.app.value === NGWORD_EXAPP_ID) {
    return NGWORD_ADMIN_PATH;
  }
  return item.app.isDefault ? `/${item.app.value}` : `/apps/${item.teamIdKey}/${item.app.value}`;
};
