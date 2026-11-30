export type NotebookLlmConfig = {
  enabled: boolean;
  model?: string;
  base_url?: string;
};

export type NotebookMcpStatus = {
  enabled: boolean;
  shared?: boolean;
  tools?: string[];
};

export type NotebookMcp = {
  id: string;
  catalog_id: string;
  name: string;
  kind: 'builtin' | 'remote' | string;
  url: string;
  description: string;
  prompt: string;
  default_prompt?: string;
  prompt_is_default?: boolean;
  tools: string[];
  connected: boolean;
  available: boolean;
  builtin: boolean;
  enabled?: boolean;
};

export type NotebookConfig = {
  enabled?: boolean;
  error?: string;
  accept?: string[];
  max_upload_bytes?: number;
  retention_days?: number;
  llm?: NotebookLlmConfig;
  tools?: string[];
  mcp?: {
    knowledge?: NotebookMcpStatus;
    catalog?: { catalog_id: string; name: string; description: string }[];
  };
};

export type NotebookSessionSummary = {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  item_count?: number;
  filled_count?: number;
};

export type NotebookCitation = {
  n?: number;
  display_name: string;
  text?: string;
};

export type NotebookItem = {
  id: string;
  label: string;
  value: string;
  citations?: NotebookCitation[];
  message_id?: string;
};

export type NotebookPiiHit = {
  category: string;
  match?: string;
  context?: string;
  offset?: number;
};

export type NotebookBriefing = {
  summary?: string;
  terms?: string[];
  outline?: string[];
  ocr?: boolean;
  // スキャン PDF の文字認識が登録後に走っている間 true。完了すると消える。
  ocr_pending?: boolean;
  kind?: string;
  described?: boolean;
  // 本文の読み取りが応答のあとで進んでいる間 "processing"。終わると消える。
  ingest?: string;
  pii?: {
    warned?: boolean;
    categories?: string[];
    message?: string;
    hits?: NotebookPiiHit[];
  };
};

export type NotebookFile = {
  id: string;
  filename: string;
  error?: string | null;
  created_at: string;
  node_count?: number;
  briefing?: NotebookBriefing;
};

export type NotebookKnowledgeRef = {
  id: string;
  scope: string;
  doc_id: string;
  source: string;
  title: string;
  created_at: string;
  node_count?: number;
  briefing?: NotebookBriefing;
};

export type NotebookToolTrace = {
  name: string;
  result?: string;
};

export type NotebookDraft = {
  label: string;
  value: string;
  citations?: NotebookCitation[];
};

export type NotebookMessage = {
  id: string;
  role: 'user' | 'assistant' | string;
  content: string;
  citations?: NotebookCitation[];
  tool_trace?: NotebookToolTrace[];
  source_labels?: string[];
  drafts?: NotebookDraft[];
  open_editor?: boolean;
  created_at: string;
};

export type NotebookSourceOption = {
  id: string;
  name: string;
};

export type NotebookSkill = {
  id: string;
  name: string;
  personality: string;
  instructions: string;
  tools: string[];
  created_at?: string;
  updated_at?: string;
};

export type NotebookManuscript = {
  form?: '' | 'document' | 'slides';
  chapters?: { label: string; value: string }[];
  markdown?: string;
};

export type NotebookScheduleDate = {
  start_time: string;
  end_time?: string | null;
  is_all_day?: boolean;
};

export type NotebookSchedule = {
  status: 'proposed' | 'created';
  title: string;
  description: string;
  dates: NotebookScheduleDate[];
  event_id?: string;
};

export type NotebookSessionDetail = {
  id: string;
  title: string;
  instruction: string;
  editor_project_id?: string;
  manuscript?: NotebookManuscript;
  manuscript_path?: string;
  office_file?: string;
  office_ref?: string;
  slide_compose?: string;
  schedule?: NotebookSchedule | null;
  agent_mode?: '' | 'hermes' | 'simple';
  created_at: string;
  updated_at: string;
  items: NotebookItem[];
  files: NotebookFile[];
  knowledge_refs?: NotebookKnowledgeRef[];
  messages?: NotebookMessage[];
  mcps?: NotebookMcp[];
};
