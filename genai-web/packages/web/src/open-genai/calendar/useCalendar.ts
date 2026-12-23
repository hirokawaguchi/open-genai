import useSWR from 'swr';
import { ApiError, teamApi, teamApiFetcher } from '@/lib/fetcher';
import type { CalendarConfig, CalendarEvent, CalendarSource, OverlayCalendar } from './types';

export const errorMessage = (error: unknown, fallback: string): string => {
  if (error instanceof ApiError) {
    const data = error.data as { error?: string } | undefined;
    if (data?.error) {
      return data.error;
    }
  }
  return fallback;
};

export const useCalendarConfig = () => {
  const { data, error, isLoading } = useSWR<CalendarConfig>(
    'calendar/config',
    async () => {
      try {
        return await teamApiFetcher<CalendarConfig>('calendar/config');
      } catch (e) {
        if (e instanceof ApiError && (e.status === 503 || e.status === 502)) {
          const body = e.data as CalendarConfig | undefined;
          return {
            enabled: false,
            error: body?.error || errorMessage(e, 'カレンダーサービスに接続できません'),
          };
        }
        throw e;
      }
    },
    { revalidateOnFocus: false, shouldRetryOnError: false },
  );
  return {
    config: data,
    isLoading,
    unavailable: Boolean(error) || data?.enabled === false,
  };
};

type EventsPayload = {
  events: CalendarEvent[];
  sources: CalendarSource[];
  hidden: string[];
  overlayCalendars?: OverlayCalendar[];
};

export const useCalendarEvents = (enabled: boolean, from: string, to: string) => {
  const key = enabled ? `calendar/events?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}` : null;
  const { data, error, isLoading, mutate } = useSWR<EventsPayload>(key, teamApiFetcher, {
    revalidateOnFocus: false,
    shouldRetryOnError: false,
  });
  return {
    events: data?.events ?? [],
    sources: data?.sources ?? [],
    hidden: data?.hidden ?? [],
    overlayCalendars: data?.overlayCalendars ?? [],
    isLoading,
    error: error ? errorMessage(error, '予定を読み込めませんでした') : '',
    mutate,
  };
};

export const calendarApi = {
  addSource: (body: { label: string; url?: string; ics?: string }) =>
    teamApi.post('calendar/sources', body),
  refreshSource: (id: string) => teamApi.post(`calendar/sources/${id}/refresh`, {}),
  deleteSource: (id: string) => teamApi.delete(`calendar/sources/${id}`),
  setHidden: (calendarId: string, hidden: boolean) =>
    teamApi.post('calendar/hidden', { calendarId, hidden }),
  createEvent: (body: Record<string, unknown>) => teamApi.post('calendar/events', body),
  updateEvent: (id: string, body: Record<string, unknown>) => teamApi.patch(`calendar/events/${id}`, body),
  deleteEvent: (id: string) => teamApi.delete(`calendar/events/${id}`),
  feed: () => teamApi.get<{ url: string }>('calendar/feed'),
  rotateFeed: () => teamApi.post<{ url: string }>('calendar/feed/rotate', {}),
  chat: (messages: { role: string; content: string }[], agenda: string) =>
    teamApi.post<{ text: string }>('calendar/chat', { messages, agenda }),
};
