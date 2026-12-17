export type DocdiffBlock = {
  id: string;
  kind: 'heading' | 'paragraph' | 'list_item' | 'table' | string;
  text: string;
  level: number;
  grid: string[][] | null;
  page: number | null;
  bbox: number[] | null;
  warning: string;
  images?: number[];
};

export type DocdiffCell = {
  row: number;
  col: number;
  old: string;
  new: string;
};

export type DocdiffJudgment = {
  label: string;
  note: string;
  error?: string;
  group?: string;
};

export type DocdiffItem = {
  id: string;
  kind: 'change' | 'insert' | 'delete' | 'move';
  location: string;
  oldId: string | null;
  newId: string | null;
  oldSpans: number[][];
  newSpans: number[][];
  cells: DocdiffCell[];
  judgment?: DocdiffJudgment;
  adopted?: boolean;
};

export type DocdiffRelease = {
  oldVersion: string;
  newVersion: string;
  revisedOn: string;
};

export type DocdiffOptions = {
  ignoreNumbering: boolean;
  wordRevisions: 'accepted' | 'original';
  includeChrome: boolean;
};

export type DocdiffCounts = {
  change: number;
  insert: number;
  delete: number;
  move: number;
};

export type DocdiffResult = {
  id: string;
  title: string;
  compared: boolean;
  oldName: string;
  newName: string;
  oldFormat: 'docx' | 'pdf';
  newFormat: 'docx' | 'pdf';
  oldPageCount: number;
  newPageCount: number;
  warnings: string[];
  counts: DocdiffCounts;
  diffs: DocdiffItem[];
  oldBlocks: DocdiffBlock[];
  newBlocks: DocdiffBlock[];
  options: DocdiffOptions;
  release?: DocdiffRelease;
  judge?: { enabled: boolean; remaining: number };
};

export type DocdiffSummary = {
  id: string;
  title: string;
  oldName: string;
  newName: string;
  createdAt: string;
  compared: boolean;
  counts: DocdiffCounts | null;
};

export type DocdiffConfig = {
  enabled?: boolean;
  error?: string;
};
