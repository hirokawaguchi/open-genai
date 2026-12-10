export type TasklogStatus = {
  key: string;
  name: string;
  position: number;
  closed: boolean;
};

export type TasklogMember = {
  userId: string;
  role?: string;
  userName?: string;
};

export type TasklogProject = {
  id: string;
  teamId: string;
  key: string;
  name: string;
  description: string;
  mode: string;
  cadence: 'general' | 'timebox' | string;
  statuses: TasklogStatus[];
  members: TasklogMember[];
};

export type TasklogComment = {
  id: string;
  author: string;
  body: string;
  createdAt: string;
};

export type TasklogWork = {
  id: string;
  title: string;
  timeboxStart: string | null;
  size: number | null;
  status: string;
};

export type TasklogIssue = {
  id: string;
  projectId: string;
  issueKey: string;
  title: string;
  body: string;
  status: string;
  assignee: string | null;
  priority: string | null;
  startDate: string | null;
  dueDate: string | null;
  createdAt?: string;
  updatedAt?: string;
  works?: TasklogWork[];
  comments: TasklogComment[];
};

export type TasklogWikiPage = {
  id: string;
  projectId: string;
  parentId: string | null;
  title: string;
  body: string;
  tags?: string[];
  position: number;
  updatedBy: string;
  updatedAt: string;
};

export type TasklogHome = {
  enabled?: boolean;
  error?: string;
  userId?: string;
  teamId: string | null;
  isAdmin?: boolean;
  isMember?: boolean;
  teams?: { teamId: string; teamName: string; admin: boolean; member: boolean }[];
  generalProjects?: TasklogProject[];
  generalIssues?: TasklogIssue[];
  members?: { userId: string; userName: string }[];
  boxes?: { current?: { start: string } };
};
