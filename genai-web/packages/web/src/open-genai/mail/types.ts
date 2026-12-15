export type MailSecurity = 'ssl' | 'starttls' | 'plain';

export type AttachmentMode = 'file' | 'link';

export type MailConfig = {
  enabled?: boolean;
  error?: string;
  model?: string;
  allowPrivate?: boolean;
  maxAccounts?: number;
};

export type MailAccount = {
  id: string;
  label: string;
  email: string;
  username: string;
  imapHost: string;
  imapPort: number;
  imapSecurity: MailSecurity;
  smtpHost: string;
  smtpPort: number;
  smtpSecurity: MailSecurity;
  attachmentMode: AttachmentMode;
};

export type MailFolder = {
  name: string;
  special: string;
  label: string;
};

export type MailListItem = {
  uid: string;
  subject: string;
  from: string;
  to: string;
  date: string;
  seen: boolean;
  flagged: boolean;
};

export type MailAttachment = {
  index: number;
  filename: string;
  contentType: string;
  size: number;
};

export type MailMessage = MailListItem & {
  folder: string;
  cc: string;
  text: string;
  html: string;
  messageId: string;
  references: string;
  attachments: MailAttachment[];
  snippet?: string;
};

export type MailDraft = {
  to: string;
  cc: string;
  bcc: string;
  subject: string;
  body: string;
  inReplyTo?: string;
  references?: string;
};

export type ChatTurn = {
  role: 'user' | 'assistant';
  content: string;
};

export type AccountInput = {
  label: string;
  email: string;
  username: string;
  password: string;
  imapHost: string;
  imapPort: number;
  imapSecurity: MailSecurity;
  smtpHost: string;
  smtpPort: number;
  smtpSecurity: MailSecurity;
  attachmentMode: AttachmentMode;
};
