import { useMemo, useState } from 'react';
import { Link } from 'react-router';
import { PageTitle } from '@/components/PageTitle';
import { Button } from '@/components/ui/dads/Button';
import { useRegisteredAppMeta } from '@/features/exapp/hooks/useRegisteredAppMeta';
import { COMMON_EXAPPS_TEAM_ID } from '@/features/exapps/constants';
import { CALENDAR_EXAPP_ID } from '@/layout/navItems';
import { CalendarChatIcon, CalendarPanelIcon } from './icons';
import type { CalendarEvent, CalendarView, ChatTurn, EventDraft } from './types';
import { calendarApi, errorMessage, useCalendarConfig, useCalendarEvents } from './useCalendar';

const WEEKDAYS = ['日', '月', '火', '水', '木', '金', '土'];
const HOURS = Array.from({ length: 14 }, (_, index) => index + 7);

const tokyoParts = (value: Date) => {
  const text = value.toLocaleString('sv-SE', { timeZone: 'Asia/Tokyo' });
  const [day, time] = text.split(' ');
  const [year, month, date] = day.split('-').map(Number);
  const [hour, minute] = (time || '00:00:00').split(':').map(Number);
  return { year, month, date, hour, minute };
};

const tokyoDate = (year: number, month: number, date: number, hour = 0, minute = 0) => {
  const monthIndex = month - 1;
  const normalizedYear = year + Math.floor(monthIndex / 12);
  const normalizedMonth = ((monthIndex % 12) + 12) % 12 + 1;
  return new Date(
    `${normalizedYear}-${String(normalizedMonth).padStart(2, '0')}-${String(date).padStart(2, '0')}T${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}:00+09:00`,
  );
};

const startOfDay = (value: Date) => {
  const part = tokyoParts(value);
  return tokyoDate(part.year, part.month, part.date);
};

const addDays = (value: Date, days: number) => new Date(value.getTime() + days * 86400000);

const tokyoWeekday = (value: Date) => {
  const part = tokyoParts(value);
  return new Date(Date.UTC(part.year, part.month - 1, part.date)).getUTCDay();
};

const startOfWeek = (value: Date) => addDays(startOfDay(value), -tokyoWeekday(value));

const startOfMonth = (value: Date) => {
  const part = tokyoParts(value);
  return tokyoDate(part.year, part.month, 1);
};

const sameDay = (left: Date, right: Date) => {
  const a = tokyoParts(left);
  const b = tokyoParts(right);
  return a.year === b.year && a.month === b.month && a.date === b.date;
};

const isoLocal = (value: Date) => {
  const part = tokyoParts(value);
  return `${part.year}-${String(part.month).padStart(2, '0')}-${String(part.date).padStart(2, '0')}T${String(part.hour).padStart(2, '0')}:${String(part.minute).padStart(2, '0')}:00+09:00`;
};

const monthCells = (cursor: Date) => {
  const first = startOfMonth(cursor);
  const start = startOfWeek(first);
  return Array.from({ length: 42 }, (_, index) => addDays(start, index));
};

const windowFor = (cursor: Date, view: CalendarView) => {
  if (view === 'day') {
    const start = startOfDay(cursor);
    return { from: start.toISOString(), to: addDays(start, 1).toISOString() };
  }
  if (view === 'week') {
    const start = startOfWeek(cursor);
    return { from: start.toISOString(), to: addDays(start, 7).toISOString() };
  }
  const cells = monthCells(cursor);
  return { from: cells[0].toISOString(), to: addDays(cells[41], 1).toISOString() };
};

const eventStart = (event: CalendarEvent) => new Date(event.start);
const eventEnd = (event: CalendarEvent) => new Date(event.end);

const occursOn = (event: CalendarEvent, day: Date) => {
  const start = startOfDay(day);
  const end = addDays(start, 1);
  return eventEnd(event) > start && eventStart(event) < end;
};

const formatDay = (value: Date) => {
  const part = tokyoParts(value);
  return `${part.month}月${part.date}日`;
};

const formatTime = (value: string) => {
  const part = tokyoParts(new Date(value));
  return `${String(part.hour).padStart(2, '0')}:${String(part.minute).padStart(2, '0')}`;
};

const emptyDraft = (day: Date, hour = 9): EventDraft => {
  const start = tokyoDate(tokyoParts(day).year, tokyoParts(day).month, tokyoParts(day).date, hour);
  return {
    title: '',
    notes: '',
    location: '',
    start: isoLocal(start),
    end: isoLocal(new Date(start.getTime() + 3600000)),
    allDay: false,
  };
};

const fieldClass =
  'h-8 w-full rounded-4 border border-solid-gray-420 bg-white px-2 text-dns-14N-130 text-solid-gray-900';

const SUGGESTIONS = [
  { label: '今日の予定', text: '表示している期間の予定を、日付順に短くまとめてください。' },
  { label: '空き時間', text: '表示している期間で空いている時間帯を教えてください。' },
  { label: '重なり', text: '時間が重なっている予定があれば指摘してください。' },
];

export const CalendarPage = () => {
  const { documentTitle, title, description } = useRegisteredAppMeta(
    COMMON_EXAPPS_TEAM_ID,
    CALENDAR_EXAPP_ID,
    'カレンダー',
  );
  const { config, isLoading: configLoading, unavailable } = useCalendarConfig();
  const enabled = config?.enabled === true && !unavailable;
  const [cursor, setCursor] = useState(() => startOfDay(new Date()));
  const [view, setView] = useState<CalendarView>('month');
  const [panelOpen, setPanelOpen] = useState(() =>
    typeof window !== 'undefined' && window.matchMedia('(min-width: 768px)').matches,
  );
  const [chatOpen, setChatOpen] = useState(false);
  const [linkOpen, setLinkOpen] = useState(false);
  const [selected, setSelected] = useState<CalendarEvent | null>(null);
  const [draft, setDraft] = useState<EventDraft | null>(null);
  const [sourceLabel, setSourceLabel] = useState('Google');
  const [sourceUrl, setSourceUrl] = useState('');
  const [feedUrl, setFeedUrl] = useState('');
  const [notice, setNotice] = useState('');
  const [chatInput, setChatInput] = useState('');
  const [turns, setTurns] = useState<ChatTurn[]>([]);
  const [chatBusy, setChatBusy] = useState(false);
  const range = windowFor(cursor, view);
  const calendar = useCalendarEvents(enabled, range.from, range.to);

  const calendars = useMemo(() => {
    const items = [
      { id: 'local', label: '自分の予定', color: '#1a73e8' },
      ...calendar.overlayCalendars,
      ...calendar.sources.map((item) => ({ id: item.id, label: item.label, color: item.color })),
    ];
    return items;
  }, [calendar.overlayCalendars, calendar.sources]);

  const visibleEvents = calendar.events.filter((event) => !calendar.hidden.includes(event.calendarId));

  const agenda = visibleEvents
    .slice()
    .sort((left, right) => left.start.localeCompare(right.start))
    .map((event) => {
      const when = event.allDay ? `${event.start.slice(0, 10)} 終日` : `${event.start} - ${event.end}`;
      return `${when} ${event.title}${event.location ? ` @${event.location}` : ''}`;
    })
    .join('\n');

  const shift = (amount: number) => {
    if (view === 'day') setCursor((value) => addDays(value, amount));
    else if (view === 'week') setCursor((value) => addDays(value, amount * 7));
    else {
      const part = tokyoParts(cursor);
      const next = tokyoDate(part.year, part.month + amount, 1);
      setCursor(next);
    }
    setSelected(null);
  };

  const heading =
    view === 'day'
      ? `${tokyoParts(cursor).year}年${formatDay(cursor)}`
      : `${tokyoParts(cursor).year}年${tokyoParts(cursor).month}月`;

  const openFeed = async () => {
    try {
      const res = await calendarApi.feed();
      setFeedUrl(res.data.url || '');
    } catch (error) {
      setNotice(errorMessage(error, '公開 ICS を発行できませんでした'));
    }
  };

  const saveDraft = async () => {
    if (!draft) return;
    try {
      if (draft.id) {
        await calendarApi.updateEvent(draft.id, draft);
      } else {
        await calendarApi.createEvent(draft);
      }
      setDraft(null);
      setSelected(null);
      setNotice('');
      await calendar.mutate();
    } catch (error) {
      setNotice(errorMessage(error, '予定を保存できませんでした'));
    }
  };

  const ask = async (text: string) => {
    const content = text.trim();
    if (!content || chatBusy) return;
    const next = [...turns, { role: 'user' as const, content }];
    setTurns(next);
    setChatInput('');
    setChatBusy(true);
    try {
      const res = await calendarApi.chat(next, agenda);
      setTurns([...next, { role: 'assistant', content: res.data.text }]);
    } catch (error) {
      setNotice(errorMessage(error, 'チャットに失敗しました'));
    } finally {
      setChatBusy(false);
    }
  };

  return (
    <div className='relative flex h-[calc(100dvh-var(--header-height))] min-h-0 flex-col bg-white'>
      <PageTitle title={documentTitle} />
      <header className='flex shrink-0 flex-wrap items-center gap-2 border-b border-solid-gray-420 px-3 py-1.5'>
        <h1 className='text-std-16B-170 text-solid-gray-900'>{title || 'カレンダー'}</h1>
        {description && (
          <p className='hidden min-w-0 flex-1 truncate text-dns-14N-130 text-solid-gray-600 lg:block'>
            {description}
          </p>
        )}
        {enabled && (
          <>
            <Button type='button' size='xs' variant='outline' onClick={() => shift(-1)}>
              前
            </Button>
            <Button type='button' size='xs' variant='outline' onClick={() => setCursor(startOfDay(new Date()))}>
              今日
            </Button>
            <Button type='button' size='xs' variant='outline' onClick={() => shift(1)}>
              次
            </Button>
            <p className='text-dns-14N-130 text-solid-gray-800'>{heading}</p>
            {(['month', 'week', 'day'] as CalendarView[]).map((item) => (
              <Button
                key={item}
                type='button'
                size='xs'
                variant={view === item ? 'solid-fill' : 'outline'}
                onClick={() => setView(item)}
              >
                {item === 'month' ? '月' : item === 'week' ? '週' : '日'}
              </Button>
            ))}
            <Button type='button' size='xs' variant='outline' onClick={() => setDraft(emptyDraft(cursor))}>
              予定
            </Button>
            <Button
              type='button'
              size='xs'
              variant='outline'
              onClick={() => {
                setNotice('');
                setLinkOpen(true);
                void openFeed();
              }}
            >
              連携
            </Button>
          </>
        )}
      </header>

      {(configLoading || (enabled && calendar.isLoading)) && (
        <p className='px-3 py-2 text-dns-14N-130 text-solid-gray-700'>読み込んでいます…</p>
      )}

      {(unavailable || (!configLoading && config?.enabled === false)) && (
        <div className='m-3 rounded-8 border border-solid-gray-420 bg-solid-gray-50 px-3 py-3' role='status'>
          <p className='text-std-16B-150 text-solid-gray-900'>カレンダーは現在利用できません</p>
          <p className='mt-1 text-dns-14N-130 text-solid-gray-700'>
            {config?.error || 'profile calendar で起動してください。'}
          </p>
          <pre className='mt-2 overflow-x-auto rounded-4 bg-white p-2 text-dns-14N-130 text-solid-gray-800'>
            docker compose --profile calendar up -d --build{'\n'}# または .env に COMPOSE_PROFILES=calendar
          </pre>
        </div>
      )}

      {enabled && (
        <div className='relative flex min-h-0 flex-1'>
          <aside
            className={`${
              panelOpen ? 'w-52' : 'w-10'
            } flex min-h-0 shrink-0 flex-col border-r border-solid-gray-420 bg-white`}
          >
            <div className={`flex items-center ${panelOpen ? 'justify-between px-2 py-1' : 'justify-center py-1'}`}>
              <button
                type='button'
                className='flex size-8 items-center justify-center rounded-8 text-solid-gray-700 hover:bg-solid-gray-50'
                aria-label='カレンダー一覧'
                aria-pressed={panelOpen}
                onClick={() => setPanelOpen((open) => !open)}
              >
                <CalendarPanelIcon className='size-5' />
              </button>
            </div>
            {panelOpen && (
              <>
                <div className='grid grid-cols-7 gap-0 px-2 pb-2 text-center text-[11px] text-solid-gray-600'>
                  {WEEKDAYS.map((day) => (
                    <span key={day}>{day}</span>
                  ))}
                  {monthCells(cursor).map((day) => {
                    const inMonth = tokyoParts(day).month === tokyoParts(cursor).month;
                    const today = sameDay(day, new Date());
                    return (
                      <button
                        key={day.toISOString()}
                        type='button'
                        className={`h-6 rounded-4 ${today ? 'bg-blue-900 text-white' : inMonth ? 'text-solid-gray-900' : 'text-solid-gray-400'} ${
                          sameDay(day, cursor) && !today ? 'bg-blue-50' : ''
                        }`}
                        onClick={() => {
                          setCursor(startOfDay(day));
                          if (view === 'month') setView('day');
                        }}
                      >
                        {tokyoParts(day).date}
                      </button>
                    );
                  })}
                </div>
                <div className='min-h-0 flex-1 space-y-1 overflow-y-auto px-2 pb-2'>
                  {calendars.map((item) => {
                    const hidden = calendar.hidden.includes(item.id);
                    return (
                      <label key={item.id} className='flex items-center gap-2 text-dns-14N-130 text-solid-gray-800'>
                        <input
                          type='checkbox'
                          checked={!hidden}
                          onChange={() => {
                            void calendarApi.setHidden(item.id, !hidden).then(() => calendar.mutate());
                          }}
                        />
                        <span className='size-2.5 shrink-0 rounded-full' style={{ background: item.color }} />
                        <span className='truncate'>{item.label}</span>
                      </label>
                    );
                  })}
                  {calendar.sources.some((item) => item.error) && (
                    <p className='text-[11px] text-red-800'>取得できない連携があります。連携から更新してください。</p>
                  )}
                </div>
              </>
            )}
          </aside>

          <section className='min-h-0 min-w-0 flex-1 overflow-auto'>
            {view === 'month' && (
              <div className='grid h-full min-h-[32rem] grid-cols-7 grid-rows-[auto_repeat(6,minmax(0,1fr))]'>
                {WEEKDAYS.map((day) => (
                  <div key={day} className='border-b border-r border-solid-gray-200 px-1 py-1 text-center text-[11px] text-solid-gray-600'>
                    {day}
                  </div>
                ))}
                {monthCells(cursor).map((day) => {
                  const items = visibleEvents.filter((event) => occursOn(event, day)).slice(0, 4);
                  return (
                    <div
                      key={day.toISOString()}
                      className={`min-h-20 border-b border-r border-solid-gray-200 p-1 ${
                        tokyoParts(day).month === tokyoParts(cursor).month ? 'bg-white' : 'bg-solid-gray-50'
                      }`}
                      onDoubleClick={() => setDraft(emptyDraft(day))}
                    >
                      <button
                        type='button'
                        className={`mb-1 text-[11px] ${sameDay(day, new Date()) ? 'font-bold text-blue-900' : 'text-solid-gray-700'}`}
                        onClick={() => {
                          setCursor(startOfDay(day));
                          setView('day');
                        }}
                      >
                        {tokyoParts(day).date}
                      </button>
                      <div className='space-y-0.5'>
                        {items.map((event) => (
                          <button
                            key={event.id}
                            type='button'
                            className='block w-full truncate rounded-4 px-1 text-left text-[11px] text-white'
                            style={{ background: event.color || '#1a73e8' }}
                            onClick={() => setSelected(event)}
                          >
                            {event.allDay ? event.title : `${formatTime(event.start)} ${event.title}`}
                          </button>
                        ))}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}

            {view !== 'month' && (
              <div className={`grid ${view === 'week' ? 'grid-cols-7' : 'grid-cols-1'} min-h-full`}>
                {(view === 'week'
                  ? Array.from({ length: 7 }, (_, index) => addDays(startOfWeek(cursor), index))
                  : [startOfDay(cursor)]
                ).map((day) => (
                  <div key={day.toISOString()} className='border-r border-solid-gray-200'>
                    <div className='border-b border-solid-gray-200 px-2 py-1 text-dns-14N-130'>
                      {WEEKDAYS[tokyoWeekday(day)]} {tokyoParts(day).date}
                    </div>
                    <div className='space-y-1 p-1'>
                      {visibleEvents
                        .filter((event) => event.allDay && occursOn(event, day))
                        .map((event) => (
                          <button
                            key={event.id}
                            type='button'
                            className='block w-full truncate rounded-4 px-1 text-left text-[11px] text-white'
                            style={{ background: event.color || '#1a73e8' }}
                            onClick={() => setSelected(event)}
                          >
                            {event.title}
                          </button>
                        ))}
                    </div>
                    {HOURS.map((hour) => (
                      <button
                        key={hour}
                        type='button'
                        className='flex h-12 w-full items-start border-t border-solid-gray-100 px-1 text-left text-[11px] text-solid-gray-500'
                        onClick={() => setDraft(emptyDraft(day, hour))}
                      >
                        <span className='w-8 shrink-0'>{hour}:00</span>
                        <span className='min-w-0 flex-1 space-y-0.5'>
                          {visibleEvents
                            .filter((event) => !event.allDay && occursOn(event, day) && tokyoParts(eventStart(event)).hour === hour)
                            .map((event) => (
                              <span
                                key={event.id}
                                className='block truncate rounded-4 px-1 text-white'
                                style={{ background: event.color || '#1a73e8' }}
                                onClick={(click) => {
                                  click.stopPropagation();
                                  setSelected(event);
                                }}
                              >
                                {formatTime(event.start)} {event.title}
                              </span>
                            ))}
                        </span>
                      </button>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </section>

          {selected && (
            <div className='absolute bottom-3 left-56 z-10 w-72 rounded-8 border border-solid-gray-420 bg-white p-3 shadow-2'>
              <p className='text-std-16B-170 text-solid-gray-900'>{selected.title}</p>
              <p className='mt-1 text-dns-14N-130 text-solid-gray-700'>
                {selected.allDay ? selected.start.slice(0, 10) : `${formatTime(selected.start)} - ${formatTime(selected.end)}`}
              </p>
              {selected.location && <p className='text-dns-14N-130 text-solid-gray-700'>{selected.location}</p>}
              {selected.notes && <p className='mt-1 whitespace-pre-wrap text-dns-14N-130 text-solid-gray-700'>{selected.notes}</p>}
              <div className='mt-2 flex flex-wrap gap-1'>
                {selected.href && (
                  <Link className='text-dns-14N-130 text-blue-900 underline' to={selected.href}>
                    元の画面
                  </Link>
                )}
                {selected.editable && (
                  <>
                    <Button
                      type='button'
                      size='xs'
                      variant='outline'
                      onClick={() =>
                        setDraft({
                          id: selected.id,
                          title: selected.title,
                          notes: selected.notes,
                          location: selected.location,
                          start: selected.start,
                          end: selected.end,
                          allDay: selected.allDay,
                        })
                      }
                    >
                      直す
                    </Button>
                    <Button
                      type='button'
                      size='xs'
                      variant='outline'
                      onClick={() => {
                        void calendarApi.deleteEvent(selected.id).then(() => {
                          setSelected(null);
                          return calendar.mutate();
                        });
                      }}
                    >
                      削除
                    </Button>
                  </>
                )}
                <Button type='button' size='xs' variant='text' onClick={() => setSelected(null)}>
                  閉じる
                </Button>
              </div>
            </div>
          )}

          <div className='flex shrink-0'>
            {chatOpen && (
              <section className='absolute inset-y-0 right-10 z-20 flex w-[360px] min-w-0 max-w-[calc(100%-4.5rem)] flex-col overflow-hidden border-l border-solid-gray-420 bg-white shadow-2'>
                <div className='flex items-center justify-between border-b border-solid-gray-420 px-3 py-2'>
                  <h2 className='text-std-16B-170 text-solid-gray-900'>チャット</h2>
                  <Button type='button' size='xs' variant='text' onClick={() => setChatOpen(false)}>
                    閉じる
                  </Button>
                </div>
                <div className='flex flex-wrap gap-1 border-b border-solid-gray-420 p-2'>
                  {SUGGESTIONS.map((item) => (
                    <Button key={item.label} type='button' size='xs' variant='outline' onClick={() => void ask(item.text)}>
                      {item.label}
                    </Button>
                  ))}
                </div>
                <div className='min-h-0 flex-1 space-y-3 overflow-y-auto p-3'>
                  {turns.length === 0 && (
                    <p className='text-dns-14N-130 text-solid-gray-700'>表示中の予定について頼めます。</p>
                  )}
                  {turns.map((turn, index) => (
                    <div key={`${turn.role}-${index}`} className={turn.role === 'user' ? 'text-right' : ''}>
                      <p
                        className={`inline-block max-w-full whitespace-pre-wrap rounded-8 px-3 py-2 text-left text-std-16N-170 ${
                          turn.role === 'user' ? 'bg-blue-100 text-solid-gray-900' : 'bg-solid-gray-50 text-solid-gray-900'
                        }`}
                      >
                        {turn.content}
                      </p>
                    </div>
                  ))}
                  {chatBusy && <p className='text-dns-14N-130 text-solid-gray-600'>考えています…</p>}
                </div>
                <form
                  className='border-t border-solid-gray-420 p-2'
                  onSubmit={(event) => {
                    event.preventDefault();
                    void ask(chatInput);
                  }}
                >
                  <textarea
                    className='min-h-16 w-full rounded-8 border border-solid-gray-420 px-3 py-2 text-std-16N-170'
                    aria-label='チャット'
                    placeholder='明日の空きは、期限が近いものは'
                    value={chatInput}
                    onChange={(event) => setChatInput(event.target.value)}
                  />
                  <div className='mt-2 flex justify-end'>
                    <Button type='submit' size='sm' variant='solid-fill' aria-disabled={!chatInput.trim()}>
                      送る
                    </Button>
                  </div>
                </form>
              </section>
            )}
            <nav className='flex w-10 shrink-0 flex-col items-center border-l border-solid-gray-420 bg-white py-1' aria-label='チャット'>
              <button
                type='button'
                className='flex size-10 items-center justify-center rounded-8 text-solid-gray-700 hover:bg-solid-gray-50 focus-visible:outline-4 focus-visible:outline-black aria-pressed:bg-blue-50 aria-pressed:text-blue-900'
                aria-pressed={chatOpen}
                aria-label='チャット'
                title='チャット'
                onClick={() => setChatOpen((open) => !open)}
              >
                <CalendarChatIcon className='size-6' />
              </button>
            </nav>
          </div>
        </div>
      )}

      {notice && (
        <p className='border-t border-red-200 bg-red-50 px-3 py-2 text-dns-14N-130 text-red-800' role='alert'>
          {notice}
        </p>
      )}
      {calendar.error && (
        <p className='border-t border-red-200 bg-red-50 px-3 py-2 text-dns-14N-130 text-red-800' role='alert'>
          {calendar.error}
        </p>
      )}

      {draft && (
        <div className='absolute inset-0 z-30 flex items-center justify-center bg-black/20 p-3'>
          <form
            className='w-full max-w-md rounded-8 bg-white p-3 shadow-2'
            onSubmit={(event) => {
              event.preventDefault();
              void saveDraft();
            }}
          >
            <h2 className='text-std-16B-170'>{draft.id ? '予定を直す' : '予定を足す'}</h2>
            <p className='mt-1 text-[11px] text-solid-gray-600'>普段の予定は Google / Outlook 側で直します。ここは補助です。</p>
            <label className='mt-2 block text-dns-14N-130'>
              題名
              <input className={fieldClass} value={draft.title} onChange={(event) => setDraft({ ...draft, title: event.target.value })} />
            </label>
            <label className='mt-2 flex items-center gap-2 text-dns-14N-130'>
              <input
                type='checkbox'
                checked={draft.allDay}
                onChange={(event) => setDraft({ ...draft, allDay: event.target.checked })}
              />
              終日
            </label>
            <label className='mt-2 block text-dns-14N-130'>
              開始
              <input className={fieldClass} value={draft.start} onChange={(event) => setDraft({ ...draft, start: event.target.value })} />
            </label>
            <label className='mt-2 block text-dns-14N-130'>
              終了
              <input className={fieldClass} value={draft.end} onChange={(event) => setDraft({ ...draft, end: event.target.value })} />
            </label>
            <label className='mt-2 block text-dns-14N-130'>
              場所
              <input className={fieldClass} value={draft.location} onChange={(event) => setDraft({ ...draft, location: event.target.value })} />
            </label>
            <label className='mt-2 block text-dns-14N-130'>
              メモ
              <textarea
                className='min-h-16 w-full rounded-4 border border-solid-gray-420 px-2 py-1 text-dns-14N-130'
                value={draft.notes}
                onChange={(event) => setDraft({ ...draft, notes: event.target.value })}
              />
            </label>
            <div className='mt-3 flex justify-end gap-2'>
              <Button type='button' size='xs' variant='text' onClick={() => setDraft(null)}>
                やめる
              </Button>
              <Button type='submit' size='xs' variant='solid-fill'>
                保存
              </Button>
            </div>
          </form>
        </div>
      )}

      {linkOpen && (
        <div className='absolute inset-0 z-30 flex items-center justify-center bg-black/20 p-3'>
          <div className='w-full max-w-lg rounded-8 bg-white p-3 shadow-2'>
            <div className='flex items-center justify-between'>
              <h2 className='text-std-16B-170'>連携</h2>
              <Button
                type='button'
                size='xs'
                variant='text'
                onClick={() => {
                  setLinkOpen(false);
                  setNotice('');
                }}
              >
                閉じる
              </Button>
            </div>
            <p className='mt-1 text-[11px] text-solid-gray-600'>
              普段のカレンダーはそのまま使います。ICS の反映は相手側で数時間遅れることがあります。題名に個人情報は書かないでください。
            </p>
            <div className='mt-2 grid gap-2 sm:grid-cols-[7rem_1fr_auto]'>
              <input className={fieldClass} value={sourceLabel} onChange={(event) => setSourceLabel(event.target.value)} aria-label='連携名' />
              <input
                className={fieldClass}
                value={sourceUrl}
                onChange={(event) => setSourceUrl(event.target.value)}
                placeholder='https://calendar.example.jp/secret.ics'
                aria-label='ICS URL'
              />
              <Button
                type='button'
                size='xs'
                variant='solid-fill'
                onClick={() => {
                  void calendarApi
                    .addSource({ label: sourceLabel, url: sourceUrl })
                    .then(() => {
                      setSourceUrl('');
                      setNotice('');
                      return calendar.mutate();
                    })
                    .catch((error) => setNotice(errorMessage(error, '連携を追加できませんでした')));
                }}
              >
                追加
              </Button>
            </div>
            <label className='mt-2 block text-dns-14N-130'>
              ICS ファイル
              <input
                type='file'
                accept='.ics,text/calendar'
                className='mt-1 block text-dns-14N-130'
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  if (!file) return;
                  void file.text().then((ics) =>
                    calendarApi
                      .addSource({ label: sourceLabel || file.name, ics })
                      .then(() => calendar.mutate())
                      .catch((error) => setNotice(errorMessage(error, 'ファイルを取り込めませんでした'))),
                  );
                }}
              />
            </label>
            <ul className='mt-2 space-y-1'>
              {calendar.sources.map((item) => (
                <li key={item.id} className='flex items-center gap-2 text-dns-14N-130'>
                  <span className='size-2.5 rounded-full' style={{ background: item.color }} />
                  <span className='min-w-0 flex-1 truncate'>
                    {item.label}
                    {item.fetchedAt ? ` ・ ${item.fetchedAt.slice(0, 16).replace('T', ' ')}` : ''}
                    {item.error ? ` ・ ${item.error}` : ''}
                  </span>
                  {item.kind === 'url' && (
                    <Button
                      type='button'
                      size='xs'
                      variant='outline'
                      onClick={() => {
                        void calendarApi.refreshSource(item.id).then(() => calendar.mutate());
                      }}
                    >
                      更新
                    </Button>
                  )}
                  <Button
                    type='button'
                    size='xs'
                    variant='text'
                    onClick={() => {
                      void calendarApi.deleteSource(item.id).then(() => calendar.mutate());
                    }}
                  >
                    外す
                  </Button>
                </li>
              ))}
            </ul>
            <div className='mt-3 border-t border-solid-gray-200 pt-2'>
              <p className='text-dns-14N-130 text-solid-gray-800'>普段のカレンダーへ出す</p>
              <p className='text-[11px] text-solid-gray-600'>
                Google は「URL で追加」、Outlook は「インターネットから購読」に、この URL を貼ります。
                {!config?.publicEndpoint && ' インターネットから届くホストが無い環境では、庁内の確認用です。'}
              </p>
              <div className='mt-1 flex gap-1'>
                <input className={fieldClass} readOnly value={feedUrl} aria-label='公開 ICS' />
                <Button
                  type='button'
                  size='xs'
                  variant='outline'
                  onClick={() => {
                    if (feedUrl) void navigator.clipboard.writeText(feedUrl);
                  }}
                >
                  コピー
                </Button>
                <Button
                  type='button'
                  size='xs'
                  variant='outline'
                  onClick={() => {
                    void calendarApi.rotateFeed().then((res) => setFeedUrl(res.data.url || ''));
                  }}
                >
                  再発行
                </Button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};
