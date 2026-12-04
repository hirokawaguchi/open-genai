export type LiveTurn = { id: string; text: string };

export const applyLiveMessage = (
  turns: LiveTurn[],
  message: { type?: string; itemId?: string; text?: string },
): LiveTurn[] => {
  if ((message.type !== 'delta' && message.type !== 'transcript') || !message.itemId) {
    return turns;
  }
  const text = message.text ?? '';
  const index = turns.findIndex((turn) => turn.id === message.itemId);
  if (index === -1) {
    return [...turns, { id: message.itemId, text }];
  }
  const next = turns.slice();
  next[index] = { id: message.itemId, text };
  return next;
};

export const liveTranscript = (turns: LiveTurn[]): string =>
  turns
    .map((turn) => turn.text.trim())
    .filter(Boolean)
    .join('\n');

/** この距離より下端に近ければ、新しい発話へ追従する。 */
export const TRANSCRIPT_FOLLOW_PX = 80;

export const transcriptFollowsBottom = (
  scrollHeight: number,
  scrollTop: number,
  clientHeight: number,
): boolean => {
  if (clientHeight <= 0) {
    return true;
  }
  return scrollHeight - scrollTop - clientHeight < TRANSCRIPT_FOLLOW_PX;
};
