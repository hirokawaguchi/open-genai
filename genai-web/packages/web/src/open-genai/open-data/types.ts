export type OpenDataConfig = { enabled: boolean; canExportMetrics: boolean };

export type Source = {
  title?: string;
  sourceUrl?: string | null;
  version?: string | null;
  updatedAt?: string | null;
  acquiredAt?: string | null;
  license?: string | null;
};

export type Resource = {
  id: string;
  title: string;
  format: string;
  hasFile: boolean;
  analysisEnabled: boolean;
  sourceUrl?: string | null;
};

export type Dataset = Source & {
  id: string;
  title: string;
  description?: string | null;
  category?: string | null;
  year?: string | number | null;
  resourceCount: number;
};

export type DatasetDetail = Dataset & {
  resources: Resource[];
  resourceOffset: number;
  resourceLimit: number;
};

export type DatasetQuery = {
  q: string;
  category: string;
  format: string;
  year: string;
  normalized: boolean;
};

export type DatasetPage = {
  items: Dataset[];
  total: number;
  offset: number;
  limit: number;
  version?: string;
};

export type NaturalSearchResult = {
  items: Dataset[];
  queries: string[];
  hasMore: boolean;
  version: string;
};

export type AnalysisStart = { resourceId: string; question: string };

export type AssetColumn = {
  name: string;
  type: string;
  label?: string | null;
  unit?: string | null;
  aggregatable?: boolean;
};

export type Asset = Source & {
  id: string;
  datasetId: string;
  title: string;
  format: string;
  analysisEnabled: boolean;
  columns: AssetColumn[];
};

export const OPERATIONS = {
  count: '件数',
  sum: '合計',
  avg: '平均',
  min: '最小値',
  max: '最大値',
} as const;

export const OPERATORS = {
  eq: '等しい (=)',
  ne: '等しくない (≠)',
  gt: 'より大きい (>)',
  gte: '以上 (≥)',
  lt: 'より小さい (<)',
  lte: '以下 (≤)',
} as const;

export const CHARTS = { none: 'なし', bar: '棒グラフ', line: '折れ線グラフ' } as const;

export type Cell = string | number | boolean | null;
export type AnalysisFilter = {
  column: string;
  operator: keyof typeof OPERATORS;
  value: string | number | null;
};
export type AnalysisPlan = {
  operation: keyof typeof OPERATIONS;
  measure?: string | null;
  groupBy?: string | null;
  filters: AnalysisFilter[];
  chart?: keyof typeof CHARTS | null;
};

export type AnalysisRequest = { resourceId: string; plan: AnalysisPlan; version?: string };
export type AnalysisProposal = {
  plan?: AnalysisPlan | null;
  clarification?: string | string[] | null;
};

export type TableColumn =
  | string
  | { name?: string; key?: string; id?: string; label?: string; title?: string };
export type TableRow = Cell[] | Record<string, Cell>;
export type ResultTable = { columns: TableColumn[]; rows: TableRow[] };
export type AnalysisResult = ResultTable & {
  plan: AnalysisPlan;
  chart?: keyof typeof CHARTS | null;
  source?: Source;
  unit?: string | null;
};

export type CleaningOptions = {
  sheet?: string;
  headerRow: number;
  dropBlankRows: boolean;
  renameColumns: Record<string, string>;
  encoding?: 'utf-8' | 'cp932';
};

export type CleaningRequest = { resourceId: string; options: CleaningOptions };
export type CleaningScore = {
  format: string;
  tables: number;
  levels: Record<string, Record<string, unknown>>;
};
export type CleaningPreview = {
  canExport: boolean;
  sheets: string[];
  before: Cell[][];
  after: Cell[][];
  beforeRowCount?: number;
  afterRowCount?: number;
  previewTruncated?: boolean;
  omittedIssueCount?: number;
  issues: { code: string; message: string; location?: string; blocking?: boolean }[];
  changes: { code: string; message: string; count: number }[];
  scores: {
    before: CleaningScore | number | null;
    after: CleaningScore | number | null;
    engine?: string;
    version?: string;
    status?: string;
  };
  confirmation?: string | null;
  source?: Source;
  ods?: {
    name: string;
    version: string;
    sourceUrl: string;
    status: 'not-evaluated' | 'needs-review' | 'matches-configured-rules';
    issueCount: number;
    issues: { code: string; message: string; location: string }[];
  };
};

export type TrialEvent = {
  feature: 'catalog' | 'analysis' | 'cleaning';
  variant: 'current' | 'pilot' | 'raw' | 'api' | 'natural';
  taskCode: string;
  success: boolean;
  elapsedSeconds: number;
  reworkSeconds: number;
};
