export type KouyoubunProfile = 'strict' | 'standard' | 'plain';
export type KouyoubunKind = 'auto' | 'normal' | 'speech';

export type KouyoubunFinding = {
  line: number;
  col: number;
  rule: string;
  severity: string;
  text: string;
  suggestion: string;
  ref: string;
  fixable?: boolean;
};

export type KouyoubunSummary = {
  必須: number;
  推奨: number;
  判断: number;
};

export type KouyoubunKeigo = {
  word: string;
  count: number;
  lines: number[];
  over: boolean;
};

export type KouyoubunChange = {
  line: number;
  before: string;
  after: string;
  rule: string;
  ref: string;
  level: string;
};

export type KouyoubunInspect = {
  profile: KouyoubunProfile;
  kind: string;
  kindWords: string[];
  findings: KouyoubunFinding[];
  summary: KouyoubunSummary;
  keigo: KouyoubunKeigo[];
};

export type KouyoubunFix = KouyoubunInspect & {
  fixed: string;
  changes: KouyoubunChange[];
  changeCount: number;
};

export type KouyoubunCase = {
  id: string;
  title: string;
  sourceName: string;
  sourceKind: string;
  profile: KouyoubunProfile;
  kanji: boolean;
  kind: KouyoubunKind;
  inspected: boolean;
  fixed: boolean;
  summary: Partial<KouyoubunSummary>;
  changeCount: number;
  createdAt: string;
  updatedAt: string;
  sourceText?: string;
  inspect?: KouyoubunInspect | null;
  fix?: KouyoubunFix | null;
};

export type KouyoubunConfig = {
  enabled?: boolean;
  error?: string;
};
