export type TalkStamp = { id: string; label: string };

export type TalkBridgeConfig = {
  enabled?: boolean;
  gateways?: string[];
};

export type TalkConfig = {
  enabled: boolean;
  stamps?: TalkStamp[];
  bridge?: TalkBridgeConfig;
  error?: string;
};

export type TalkRoomMember = { userId: string; displayName: string };

export type TalkRoom = {
  id: string;
  name: string;
  creatorId: string;
  createdAt: string;
  bridgeGateway?: string;
  memberCount?: number;
  unread?: number;
  preview?: string;
  members?: TalkRoomMember[];
};

export type TalkAttachment = {
  id: string;
  filename: string;
  size: number;
  mediaType: string;
};

export type TalkReaction = { userId: string; stampId: string };

export type TalkProposal = {
  id: string;
  kind: 'chosei_event' | 'ledger_row' | 'task_issue' | 'notebook_source';
  payload: Record<string, unknown>;
  status: 'pending' | 'confirming' | 'done' | 'cancelled';
  askedBy: string;
  confirmedBy: string;
  targetId: string;
  summary: string;
};

export type TalkMessage = {
  id: string;
  roomId: string;
  kind: 'text' | 'stamp' | 'file' | 'agent' | 'system';
  authorId: string;
  authorName: string;
  body: string;
  stampId: string;
  stampLabel: string;
  createdAt: string;
  deleted?: boolean;
  mine?: boolean;
  mentions: string[];
  reactions: TalkReaction[];
  attachments: TalkAttachment[];
  proposal: TalkProposal | null;
  bridged?: boolean;
};

export type TalkPii = {
  warned?: boolean;
  categories?: string[];
  message?: string;
};

export type TalkBookmark = {
  messageId: string;
  roomId: string;
  roomName: string;
  authorName: string;
  preview: string;
  createdAt: string;
  deleted?: boolean;
};

export type TalkDirectory = { members: TalkRoomMember[] };
export type TalkTeams = { teams: { teamId: string; teamName: string }[] };
