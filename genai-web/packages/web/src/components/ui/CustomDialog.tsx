import { Dialog, DialogBackdrop, DialogPanel, DialogTitle } from '@headlessui/react';
import { ReactNode } from 'react';
import { CloseIcon, HamburgerMenuButton } from '@/components/ui/dads/HamburgerMenuButton';

// NOTE: Headless UI がデフォルトで Light Dismiss なので、それを無効にするため
const disableLightDismiss = () => {};

type CustomDialogHeaderProps = {
  className?: string;
  children: ReactNode;
  hasClose?: boolean;
  onClose?: () => void;
};

export const CustomDialogHeader = (props: CustomDialogHeaderProps) => {
  const { className, children, hasClose, onClose } = props;

  return (
    <div
      className={`flex items-center justify-between gap-2 border-b border-b-solid-gray-420 pb-2 ${className ?? ''}`}
    >
      <DialogTitle as='h2' className='flex gap-4 text-std-24B-150'>
        {children}
      </DialogTitle>
      {hasClose && (
        <HamburgerMenuButton className='p-1' onClick={onClose}>
          <CloseIcon className='flex-none' />
          閉じる
        </HamburgerMenuButton>
      )}
    </div>
  );
};

type CustomDialogBodyProps = {
  className?: string;
  children: ReactNode;
};

export const CustomDialogBody = (props: CustomDialogBodyProps) => {
  const { className, children } = props;

  return <div className={`mt-4 ${className ?? ''}`}>{children}</div>;
};

type CustomDialogPanelProps = {
  className?: string;
  widthClass?: string;
  children: ReactNode;
};

export const CustomDialogPanel = (props: CustomDialogPanelProps) => {
  const { className, widthClass = 'max-w-2xl', children } = props;

  return (
    <DialogPanel
      className={`w-full ${widthClass} rounded-8 border border-solid-gray-420 bg-white p-6 text-left align-middle shadow-xl ${className ?? ''}`}
    >
      {children}
    </DialogPanel>
  );
};

type CustomDialogProps = {
  className?: string;
  isOpen: boolean;
  position?: 'top' | 'center';
  /** content はヘッダーと左メニューを残し、アプリ本体の幅に収める。 */
  frame?: 'viewport' | 'content';
  children: ReactNode;
  onClose?: () => void;
};

export const CustomDialog = (props: CustomDialogProps) => {
  const { className, isOpen, position = 'center', frame = 'viewport', children, onClose } = props;
  const overlayClass =
    frame === 'content'
      ? 'fixed top-(--header-height) right-0 bottom-0 left-0 md:left-60'
      : 'fixed inset-0';

  return (
    <Dialog
      open={isOpen}
      className={`${className ?? ''} relative z-50`}
      onClose={disableLightDismiss}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          onClose?.();
        }
      }}
    >
      <DialogBackdrop className={`${overlayClass} bg-black/30 forced-colors:bg-[#000b]`} />

      <div className={`${overlayClass} overflow-y-auto [scrollbar-gutter:stable]`}>
        <div
          className={`flex min-h-full justify-center p-4 text-center ${position === 'top' ? 'items-start pt-10 lg:pt-20' : 'items-center'}`}
        >
          {children}
        </div>
      </div>
    </Dialog>
  );
};
