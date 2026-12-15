import { useSyncExternalStore } from 'react';
import { createPortal } from 'react-dom';
import { BrowserWindowPage } from './BrowserWindowPage';
import { getBrowserLaunchUrl, getBrowserPipMount, subscribeBrowserLaunchUrl, subscribeBrowserPip } from './browserWindow';

/** アドレスバーのないウィンドウへ、起動ページが閉じても残る画面を出す。 */
export const BrowserPipHost = () => {
  const mount = useSyncExternalStore(subscribeBrowserPip, getBrowserPipMount, () => null);
  const startUrl = useSyncExternalStore(subscribeBrowserLaunchUrl, getBrowserLaunchUrl, () => '');
  if (!mount) {
    return null;
  }
  return createPortal(<BrowserWindowPage startUrl={startUrl} />, mount);
};
