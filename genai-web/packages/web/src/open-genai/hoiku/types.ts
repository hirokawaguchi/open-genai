export type HoikuDataRuleSection = {
  heading?: string;
  paragraphs?: string[];
  items?: string[];
};

export type HoikuDataRules = {
  intro?: string;
  sections?: HoikuDataRuleSection[];
};

export type HoikuConfig = {
  enabled?: boolean;
  error?: string;
  mapping?: HoikuMapping;
  maxBytes?: number;
  dataRules?: HoikuDataRules;
};

export type HoikuMapping = {
  children: Record<string, string>;
  daycares: Record<string, string>;
  output: Record<string, string>;
  combination: Record<string, string>;
};

export type HoikuIssue = {
  message?: string;
  type?: string;
  code?: number | null;
};

export type HoikuValidation = {
  ok: boolean;
  errors: HoikuIssue[];
  warnings: string[];
  summary: {
    children_count?: number;
    daycares_count?: number;
  };
};

export type HoikuResultRow = {
  childId: string;
  householdId: string;
  age: string | number;
  score?: string;
  siblingPattern?: string;
  enrolledDaycareId?: string;
  preferenceRank?: string | number;
  outcome?: string;
  daycareId: string;
  daycareName: string;
};

export type HoikuResult = {
  assigned: number;
  applied: number;
  unassigned: number;
  transferBack: number;
  byAge: Record<string, { applied?: number; matched?: number; assigned?: number } | number>;
  rows: HoikuResultRow[];
  meta: Record<string, unknown>;
};

export type HoikuSummary = {
  id: string;
  title: string;
  childrenName: string;
  daycaresName: string;
  combinationName: string;
  validated: boolean;
  valid: boolean;
  matched: boolean;
  applied: number;
  assigned: number;
  updatedAt: string;
};

export type HoikuCase = HoikuSummary & {
  mapping: HoikuMapping;
  validation: HoikuValidation | null;
  result: HoikuResult | null;
};
