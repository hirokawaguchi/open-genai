import { releaseBrowserMic } from './browserMic';

export const BROWSER_WINDOW_PATH = '/browser/window';
export const BROWSER_WINDOW_NAME = 'open-genai-browser';
export const BROWSER_VIEW_ROOT_ID = 'browser-view-root';

/** 遠隔ブラウザに渡してよい URL か。閉域やプライベートアドレスは渡さない。 */
export const canOpenInAppBrowser = (url: string): boolean => {
  try {
    const parsed = new URL(url);
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') return false;
    if (parsed.port && parsed.port !== '80' && parsed.port !== '443') return false;
    const host = parsed.hostname.toLowerCase().replace(/^\[|\]$/g, '');
    if (host === 'localhost' || host.endsWith('.localhost') || host.endsWith('.local') || host.endsWith('.internal')) {
      return false;
    }
    if (host === '::1' || host.startsWith('127.') || host.startsWith('10.') || host.startsWith('192.168.') || host.startsWith('169.254.')) {
      return false;
    }
    const parts = host.split('.').map((part) => Number(part));
    if (parts.length === 4 && parts.every((part) => Number.isInteger(part) && part >= 0 && part <= 255)) {
      const second = parts[1] ?? 0;
      if (parts[0] === 172 && second >= 16 && second <= 31) return false;
    }
    return true;
  } catch {
    return false;
  }
};

type PictureInPicture = {
  requestWindow: (options: { width: number; height: number }) => Promise<Window>;
  window: Window | null;
};

type ViewState = { mount: HTMLElement; win: Window } | null;

let viewState: ViewState = null;
const viewListeners = new Set<() => void>();
let launchUrl = '';
const launchListeners = new Set<() => void>();

export const setBrowserLaunchUrl = (url: string) => {
  launchUrl = url;
  for (const listener of launchListeners) {
    listener();
  }
};

export const getBrowserLaunchUrl = (): string => launchUrl;

export const subscribeBrowserLaunchUrl = (listener: () => void) => {
  launchListeners.add(listener);
  return () => {
    launchListeners.delete(listener);
  };
};

const windowPath = (url?: string) =>
  url ? `${BROWSER_WINDOW_PATH}?url=${encodeURIComponent(url)}` : BROWSER_WINDOW_PATH;

const viewSize = () => {
  const availW = window.screen.availWidth || 1280;
  const availH = window.screen.availHeight || 840;
  return {
    width: Math.round(Math.min(availW, Math.max(960, availW * 0.92))),
    height: Math.round(Math.min(availH, Math.max(640, availH * 0.92))),
  };
};

const pictureInPicture = (): PictureInPicture | null => {
  const api = (window as Window & { documentPictureInPicture?: PictureInPicture })
    .documentPictureInPicture;
  return api ?? null;
};

const publishView = (next: ViewState) => {
  viewState = next;
  for (const listener of viewListeners) {
    listener();
  }
};

export const getBrowserPipMount = (): HTMLElement | null => viewState?.mount ?? null;

export const subscribeBrowserPip = (listener: () => void) => {
  viewListeners.add(listener);
  return () => {
    viewListeners.delete(listener);
  };
};

/** 別ドキュメントでも、この画面の CSS が効くようにする。 */
export const prepareViewDocument = (doc: Document): HTMLElement => {
  doc.title = 'Web ブラウザ';
  const base = doc.createElement('base');
  base.href = document.baseURI;
  doc.head.replaceChildren(base);
  for (const node of document.querySelectorAll('link[rel="stylesheet"], style')) {
    if (node instanceof HTMLLinkElement) {
      const copy = node.cloneNode(true) as HTMLLinkElement;
      copy.href = node.href;
      doc.head.appendChild(copy);
      continue;
    }
    doc.head.appendChild(node.cloneNode(true));
  }
  try {
    doc.adoptedStyleSheets = [...document.adoptedStyleSheets];
  } catch {
    // 別ドキュメントへ移せないスタイルは、複製した style 要素に任せる。
  }
  doc.documentElement.style.height = '100%';
  doc.body.style.height = '100%';
  doc.body.style.margin = '0';
  doc.body.style.overflow = 'hidden';
  doc.body.style.background = '#111827';
  const mount = doc.createElement('div');
  mount.id = BROWSER_VIEW_ROOT_ID;
  mount.style.height = '100%';
  doc.body.replaceChildren(mount);
  return mount;
};

/**
 * 通常の新規ウィンドウ。ブラウザのアドレスバーが残るため、対応ブラウザでは使わない。
 * 渡されたウィンドウがまだ開いていれば、読み直さずに前面へ出す。
 */
export const openBrowserWindow = (existing: Window | null, url?: string): Window | null => {
  if (existing && !existing.closed) {
    existing.focus();
    if (url) {
      existing.postMessage(
        { source: 'open-genai', type: 'browser-open-url', url },
        window.location.origin,
      );
    }
    return existing;
  }
  const { width, height } = viewSize();
  const left = Math.max(0, window.screenX + Math.round((window.outerWidth - width) / 2));
  const top = Math.max(0, window.screenY + Math.round((window.outerHeight - height) / 2));
  const features = [
    'popup=yes',
    `width=${width}`,
    `height=${height}`,
    `left=${left}`,
    `top=${top}`,
  ].join(',');
  const opened = window.open(windowPath(url), BROWSER_WINDOW_NAME, features);
  opened?.focus();
  return opened;
};

export const BROWSER_POPUP_NOTICE =
  '別ウィンドウを開けませんでした。ポップアップを許可してから、もう一度開いてください。';

/**
 * 公開の http / https は Web ブラウザアプリで開く。
 * 閉域やプライベートアドレスは、通常の別ウィンドウで開く。
 * 返す window は、次にアプリを開くときに使う。通常の別ウィンドウは含めない。
 */
export const openExternalLink = async (
  existing: Window | null,
  url: string,
): Promise<{ window: Window | null; notice: string }> => {
  if (!canOpenInAppBrowser(url)) {
    const opened = window.open(url, '_blank');
    if (opened) {
      opened.opener = null;
      return { window: existing, notice: '' };
    }
    return { window: existing, notice: BROWSER_POPUP_NOTICE };
  }
  try {
    const opened = await openBrowserSurface(existing, url);
    return { window: opened, notice: opened ? '' : BROWSER_POPUP_NOTICE };
  } catch {
    return { window: existing, notice: BROWSER_POPUP_NOTICE };
  }
};

/**
 * アドレスバーのないウィンドウで Chromium を開く。
 * 未対応のブラウザだけ、アドレスバー付きの新規ウィンドウに戻す。
 */
export const openBrowserSurface = async (existing: Window | null, url?: string): Promise<Window | null> => {
  if (url) {
    setBrowserLaunchUrl(url);
  }
  const pip = pictureInPicture();
  if (!pip) {
    return openBrowserWindow(existing, url);
  }
  if (pip.window && !pip.window.closed) {
    pip.window.focus();
    return pip.window;
  }
  const { width, height } = viewSize();
  const view = await pip.requestWindow({ width, height });
  const mount = prepareViewDocument(view.document);
  publishView({ mount, win: view });
  view.addEventListener('pagehide', () => {
    if (viewState?.win === view) {
      publishView(null);
    }
    releaseBrowserMic();
  });
  return view;
};
