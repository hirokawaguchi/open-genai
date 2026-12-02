import { clearOfficeBinding } from './lastDocument';
import type { OfficeAppId } from './kinds';

const DB_NAME = 'ibisoffice-playground';
const STORE = 'files';
const KEY = 'picked';

export type StagedOfficeFile = { name: string; bytes: Uint8Array };

const lastKey = (appId: OfficeAppId) => `last:${appId}`;

const openDb = (): Promise<IDBDatabase> =>
  new Promise((resolve, reject) => {
    const open = indexedDB.open(DB_NAME, 1);
    open.onupgradeneeded = () => {
      if (!open.result.objectStoreNames.contains(STORE)) {
        open.result.createObjectStore(STORE);
      }
    };
    open.onerror = () => reject(open.error ?? new Error('IndexedDB を開けません'));
    open.onsuccess = () => resolve(open.result);
  });

/**
 * オフィスへ渡すファイルを IndexedDB に置く。
 * エディタ側が `?local=1` で開くと、iframe が `picked` を読んで削除する。
 * appId を渡すと、同じアプリへ戻ったとき用に控えも残す。
 */
export const stageOfficeFile = async (
  name: string,
  bytes: Uint8Array,
  appId?: OfficeAppId,
): Promise<void> => {
  const db = await openDb();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction(STORE, 'readwrite');
    const store = tx.objectStore(STORE);
    store.put({ name, bytes }, KEY);
    if (appId) store.put({ name, bytes }, lastKey(appId));
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error ?? new Error('ファイルを置けません'));
  });
  db.close();
  if (appId) clearOfficeBinding(appId);
};

/** iframe が読み終えて消したあとも、アプリを開き直したときに同じファイルを出す。 */
export const readRememberedOfficeFile = async (
  appId: OfficeAppId,
): Promise<StagedOfficeFile | null> => {
  const db = await openDb();
  try {
    const value = await new Promise<StagedOfficeFile | undefined>((resolve, reject) => {
      const tx = db.transaction(STORE, 'readonly');
      const req = tx.objectStore(STORE).get(lastKey(appId));
      req.onsuccess = () => resolve(req.result as StagedOfficeFile | undefined);
      req.onerror = () => reject(req.error ?? new Error('ファイルを読めません'));
    });
    if (!value || typeof value.name !== 'string' || !(value.bytes instanceof Uint8Array)) {
      return null;
    }
    return value;
  } finally {
    db.close();
  }
};
