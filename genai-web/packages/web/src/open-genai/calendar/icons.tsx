const Glyph = ({ d, className }: { d: string; className?: string }) => (
  <svg viewBox='0 -960 960 960' className={className} aria-hidden='true'>
    <path d={d} fill='currentColor' />
  </svg>
);

export const CalendarChatIcon = ({ className }: { className?: string }) => (
  <Glyph
    className={className}
    d='M240-400h320v-80H240v80Zm0-120h480v-80H240v80Zm0-120h480v-80H240v80ZM80-80v-720q0-33 23.5-56.5T160-880h640q33 0 56.5 23.5T880-800v480q0 33-23.5 56.5T800-240H240L80-80Zm126-240h594v-480H160v525l46-45Zm-46 0v-480 480Z'
  />
);

export const CalendarPanelIcon = ({ className }: { className?: string }) => (
  <Glyph
    className={className}
    d='M200-80q-33 0-56.5-23.5T120-160v-560q0-33 23.5-56.5T200-800h40v-80h80v80h320v-80h80v80h40q33 0 56.5 23.5T840-720v560q0 33-23.5 56.5T760-80H200Zm0-80h560v-400H200v400Zm0-480h560v-80H200v80Z'
  />
);
