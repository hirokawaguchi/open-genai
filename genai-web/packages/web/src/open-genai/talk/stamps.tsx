import { useId, useLayoutEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/dads/Button';
import type { TalkStamp } from './types';
import confirmed from './art/confirmed.jpg';
import congrats from './art/congrats.jpg';
import done from './art/done.jpg';
import ganbare from './art/ganbare.jpg';
import good from './art/good.jpg';
import great from './art/great.jpg';
import help from './art/help.jpg';
import later from './art/later.jpg';
import look from './art/look.jpg';
import ok from './art/ok.jpg';
import onit from './art/onit.jpg';
import otsukare from './art/otsukare.jpg';
import please from './art/please.jpg';
import question from './art/question.jpg';
import sorry from './art/sorry.jpg';
import thanks from './art/thanks.jpg';
import trouble from './art/trouble.jpg';
import urgent from './art/urgent.jpg';
import wait from './art/wait.jpg';
import welcome from './art/welcome.jpg';

const PICTURES: Record<string, string> = {
  ok,
  confirmed,
  thanks,
  please,
  onit,
  urgent,
  done,
  question,
  good,
  welcome,
  sorry,
  wait,
  help,
  otsukare,
  ganbare,
  great,
  look,
  later,
  congrats,
  trouble,
};

export const StampImage = ({ id, className }: { id: string; className?: string }) => {
  const src = PICTURES[id];
  if (!src) return null;
  return <img src={src} alt='' className={`object-contain ${className ?? ''}`} />;
};

const StickerIcon = ({ className }: { className?: string }) => (
  <svg
    viewBox='0 -960 960 960'
    width='24'
    height='24'
    className={className ?? 'size-6 shrink-0'}
    aria-hidden='true'
  >
    <path
      d='M480-480Zm0 400q-83 0-156-31.5T197-197q-54-54-85.5-127T80-480q0-83 31.5-156T197-763q54-54 127-85.5T480-880q43 0 83 8.5t77 24.5v90q-35-20-75.5-31.5T480-800q-133 0-226.5 93.5T160-480q0 133 93.5 226.5T480-160q133 0 226.5-93.5T800-480q0-32-6.5-62T776-600h86q9 29 13.5 58.5T880-480q0 83-31.5 156T763-197q-54 54-127 85.5T480-80Zm320-600v-80h-80v-80h80v-80h80v80h80v80h-80v80h-80ZM620-520q25 0 42.5-17.5T680-580q0-25-17.5-42.5T620-640q-25 0-42.5 17.5T560-580q0 25 17.5 42.5T620-520Zm-280 0q25 0 42.5-17.5T400-580q0-25-17.5-42.5T340-640q-25 0-42.5 17.5T280-580q0 25 17.5 42.5T340-520Zm140 260q68 0 123.5-38.5T684-400H276q25 63 80.5 101.5T480-260Z'
      fill='currentColor'
    />
  </svg>
);

export const StampMenu = ({
  stamps,
  disabled,
  toolbar,
  onPick,
}: {
  stamps: TalkStamp[];
  disabled?: boolean;
  toolbar?: boolean;
  onPick: (stampId: string) => void;
}) => {
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState({ top: 0, left: 0 });
  const buttonRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const menuId = useId();

  useLayoutEffect(() => {
    if (!open) return;
    const place = () => {
      const rect = buttonRef.current?.getBoundingClientRect();
      const panel = panelRef.current?.getBoundingClientRect();
      if (!rect) return;
      const width = panel?.width || 360;
      const height = panel?.height || 220;
      let left = rect.left;
      if (left + width > window.innerWidth - 8) left = window.innerWidth - width - 8;
      if (left < 8) left = 8;
      const top =
        rect.top >= height + 8 ? rect.top - height - 8 : Math.min(rect.bottom + 8, window.innerHeight - height - 8);
      setPos({ top: Math.max(8, top), left });
    };
    place();
    const onScroll = (event: Event) => {
      if (panelRef.current?.contains(event.target as Node)) return;
      place();
    };
    window.addEventListener('resize', place);
    window.addEventListener('scroll', onScroll, true);
    const onDoc = (event: MouseEvent) => {
      const target = event.target as Node;
      if (buttonRef.current?.contains(target) || panelRef.current?.contains(target)) return;
      setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        setOpen(false);
        buttonRef.current?.focus();
      }
    };
    document.addEventListener('mousedown', onDoc);
    document.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('resize', place);
      window.removeEventListener('scroll', onScroll, true);
      document.removeEventListener('mousedown', onDoc);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (stamps.length === 0) return null;

  return (
    <>
      {toolbar ? (
        <Button
          ref={buttonRef}
          type='button'
          variant='outline'
          size='md'
          className='inline-flex shrink-0 items-center justify-center gap-1'
          aria-haspopup='menu'
          aria-expanded={open}
          aria-controls={menuId}
          disabled={disabled}
          onClick={() => setOpen((value) => !value)}
        >
          <StickerIcon />
          スタンプ
        </Button>
      ) : (
        <button
          ref={buttonRef}
          type='button'
          className='inline-flex size-8 items-center justify-center rounded-8 text-solid-gray-700 hover:bg-solid-gray-50 disabled:opacity-50'
          aria-label='スタンプ'
          title='スタンプ'
          aria-haspopup='menu'
          aria-expanded={open}
          aria-controls={menuId}
          disabled={disabled}
          onClick={() => setOpen((value) => !value)}
        >
          <StickerIcon className='size-6 shrink-0' />
        </button>
      )}
      {open && (
        <div
          ref={panelRef}
          id={menuId}
          role='menu'
          aria-label='スタンプ'
          className='fixed z-50 w-[22rem] rounded-8 border border-solid-gray-420 bg-white p-2 shadow-lg'
          style={{ top: pos.top, left: pos.left }}
        >
          <div className='grid max-h-80 grid-cols-4 gap-1 overflow-y-auto overscroll-contain pr-1'>
            {stamps.map((stamp) => (
              <button
                key={stamp.id}
                type='button'
                role='menuitem'
                className='flex flex-col items-center rounded-8 px-1 py-1 hover:bg-solid-gray-50'
                aria-label={stamp.label}
                onClick={() => {
                  setOpen(false);
                  onPick(stamp.id);
                }}
              >
                <StampImage id={stamp.id} className='h-16 w-16' />
                <span className='mt-0.5 text-center text-[11px] leading-tight text-solid-gray-700'>{stamp.label}</span>
              </button>
            ))}
          </div>
        </div>
      )}
    </>
  );
};
