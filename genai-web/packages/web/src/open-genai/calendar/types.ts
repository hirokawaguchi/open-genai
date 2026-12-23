export type CalendarView = 'month' | 'week' | 'day';

export type CalendarSource = {
  id: string;
  label: string;
  color: string;
  kind: string;
  fetchedAt: string;
  error: string;
};

export type OverlayCalendar = {
  id: string;
  label: string;
  color: string;
};

export type CalendarEvent = {
  id: string;
  calendarId: string;
  source: string;
  title: string;
  notes: string;
  location: string;
  start: string;
  end: string;
  allDay: boolean;
  editable: boolean;
  href: string;
  color: string;
  calendarLabel?: string;
};

export type CalendarConfig = {
  enabled?: boolean;
  error?: string;
  model?: string;
  allowPrivate?: boolean;
  publicEndpoint?: string;
  overlayCalendars?: OverlayCalendar[];
};

export type ChatTurn = {
  role: 'user' | 'assistant';
  content: string;
};

export type EventDraft = {
  id?: string;
  title: string;
  notes: string;
  location: string;
  start: string;
  end: string;
  allDay: boolean;
};
