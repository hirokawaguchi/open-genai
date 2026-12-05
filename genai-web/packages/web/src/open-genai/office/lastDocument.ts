import type { OfficeAppId } from './kinds';

const BINDING_KEY = 'office-last-binding';

export type OfficeBinding = { appId: OfficeAppId; rowId: string; fileId: string; bound?: false };

export type OfficeRestore =
  | { type: 'stay' }
  | { type: 'ledger'; rowId: string; fileId: string; bound?: false }
  | { type: 'bytes' };

const readBindings = (): OfficeBinding[] => {
  try {
    const raw = sessionStorage.getItem(BINDING_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed.filter(
      (item): item is OfficeBinding =>
        !!item &&
        typeof item === 'object' &&
        typeof (item as OfficeBinding).appId === 'string' &&
        typeof (item as OfficeBinding).rowId === 'string' &&
        typeof (item as OfficeBinding).fileId === 'string' &&
        Boolean((item as OfficeBinding).rowId) &&
        Boolean((item as OfficeBinding).fileId),
    );
  } catch {
    return [];
  }
};

const writeBindings = (bindings: OfficeBinding[]) => {
  try {
    sessionStorage.setItem(BINDING_KEY, JSON.stringify(bindings));
  } catch {
    /* 保存できなくても画面は動く */
  }
};

/** 台帳から開いた文書の参照。添付を開いたときは、保存で元の行を上書きしない。 */
export const writeOfficeBinding = (appId: OfficeAppId, rowId: string, fileId: string, bound = true) => {
  const rest = readBindings().filter((item) => item.appId !== appId);
  writeBindings([...rest, { appId, rowId, fileId, ...(bound ? {} : { bound: false }) }]);
};

/** 書き出しや回答から開いた未保存の文書へ切り替えるとき、古い台帳の紐づけを外す。 */
export const clearOfficeBinding = (appId: OfficeAppId) => {
  writeBindings(readBindings().filter((item) => item.appId !== appId));
};

export const readOfficeBinding = (appId: OfficeAppId): OfficeBinding | null =>
  readBindings().find((item) => item.appId === appId) ?? null;

/** 同じ台帳行を参照していたアプリを無効にする。添付だけが消えた場合はそのファイルに限定する。 */
export const clearOfficeBindingsForRow = (rowId: string, fileId?: string): OfficeAppId[] => {
  const bindings = readBindings();
  const matches = (item: OfficeBinding) => item.rowId === rowId && (!fileId || item.fileId === fileId);
  const cleared = bindings.filter(matches).map((item) => item.appId);
  if (cleared.length) writeBindings(bindings.filter((item) => !matches(item)));
  return cleared;
};

/**
 * ナビから文書・表計算・スライドへ戻ったとき、どこを開くか。
 * クエリで開く指定があるときはそのまま。台帳の紐づけがあればその行。なければ直前のファイル。
 */
export const officeRestorePlan = (
  params: { local?: string | null; row?: string | null; file?: string | null },
  binding: Omit<OfficeBinding, 'appId'> | null,
): OfficeRestore => {
  if (params.local === '1' || params.row || params.file) return { type: 'stay' };
  if (binding?.rowId && binding?.fileId) {
    const { rowId, fileId, bound } = binding;
    return { type: 'ledger', rowId, fileId, ...(bound === false ? { bound } : {}) };
  }
  return { type: 'bytes' };
};
