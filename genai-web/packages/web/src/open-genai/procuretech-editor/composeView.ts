import type { EditorComposeFile } from './types';

const COMPOSE_KEY = 'procuretech-editor-compose';

export type SavedComposeFiles = {
  projectId: string;
  files: EditorComposeFile[];
  names?: string[];
  skipped?: { name: string; reason: string }[];
};

const isFile = (item: unknown): item is EditorComposeFile => {
  if (!item || typeof item !== 'object') return false;
  const file = item as EditorComposeFile;
  return typeof file.name === 'string' && typeof file.format === 'string' && typeof file.object_key === 'string';
};

export const readSavedCompose = (projectId: string): SavedComposeFiles | null => {
  try {
    const raw = sessionStorage.getItem(COMPOSE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<SavedComposeFiles>;
    if (parsed.projectId !== projectId || !Array.isArray(parsed.files)) return null;
    const files = parsed.files.filter(isFile);
    if (!files.length) return null;
    return {
      projectId,
      files,
      names: Array.isArray(parsed.names) ? parsed.names.filter((name) => typeof name === 'string') : undefined,
      skipped: Array.isArray(parsed.skipped) ? parsed.skipped : undefined,
    };
  } catch {
    return null;
  }
};

export const writeSavedCompose = (saved: SavedComposeFiles) => {
  try {
    sessionStorage.setItem(COMPOSE_KEY, JSON.stringify(saved));
  } catch {
    /* 保存できなくても画面は動く */
  }
};

export const clearSavedCompose = () => {
  try {
    sessionStorage.removeItem(COMPOSE_KEY);
  } catch {
    /* 消せなくても次の完了で上書きする */
  }
};
