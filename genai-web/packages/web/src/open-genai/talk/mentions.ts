export type MentionTarget = { id: string; label: string };

export const AGENT_MENTION: MentionTarget = { id: 'agent', label: 'エージェント' };

const boundary = (char: string | undefined) =>
  char === undefined || /\s/.test(char) || /[、。，,.!！?？)）」』】]/.test(char);

export const mentionTargets = (
  members: { userId: string; displayName: string }[],
): MentionTarget[] => {
  const list: MentionTarget[] = [AGENT_MENTION];
  for (const member of members) {
    const label = member.displayName.trim();
    if (!label || member.userId === AGENT_MENTION.id) continue;
    list.push({ id: member.userId, label });
  }
  return list;
};

const longestMatch = (rest: string, targets: MentionTarget[]) => {
  const sorted = [...targets].sort(
    (a, b) => b.label.length - a.label.length || a.label.localeCompare(b.label, 'ja'),
  );
  return sorted.find((target) => target.label && rest.startsWith(target.label) && boundary(rest[target.label.length]));
};

/** 本文の @名前 から宛先 ID を取り出す。@ の直前は先頭か空白。 */
export const mentionIdsIn = (body: string, targets: MentionTarget[]) => {
  const found: string[] = [];
  let index = 0;
  while (index < body.length) {
    if (body[index] !== '@' || (index > 0 && !/\s/.test(body[index - 1]))) {
      index += 1;
      continue;
    }
    const hit = longestMatch(body.slice(index + 1), targets);
    if (!hit) {
      index += 1;
      continue;
    }
    for (const target of targets) {
      if (target.label === hit.label && !found.includes(target.id)) found.push(target.id);
    }
    index += 1 + hit.label.length;
  }
  return found;
};

export const activeMention = (value: string, caret: number) => {
  const before = value.slice(0, caret);
  const at = before.lastIndexOf('@');
  if (at < 0) return null;
  if (at > 0 && !/\s/.test(before[at - 1])) return null;
  const query = before.slice(at + 1);
  if (/\s/.test(query)) return null;
  return { start: at, query };
};

export const filterMentions = (targets: MentionTarget[], query: string) => {
  const needle = query.trim().toLowerCase();
  if (!needle) return targets;
  return targets.filter((target) => target.label.toLowerCase().includes(needle));
};

export type MentionPart = { text: string; mention: boolean };

export const splitMentionText = (body: string, targets: MentionTarget[]): MentionPart[] => {
  const parts: MentionPart[] = [];
  let index = 0;
  let plain = '';
  const pushPlain = () => {
    if (!plain) return;
    parts.push({ text: plain, mention: false });
    plain = '';
  };
  while (index < body.length) {
    if (body[index] !== '@' || (index > 0 && !/\s/.test(body[index - 1]))) {
      plain += body[index];
      index += 1;
      continue;
    }
    const hit = longestMatch(body.slice(index + 1), targets);
    if (!hit) {
      plain += body[index];
      index += 1;
      continue;
    }
    pushPlain();
    parts.push({ text: `@${hit.label}`, mention: true });
    index += 1 + hit.label.length;
  }
  pushPlain();
  return parts;
};
