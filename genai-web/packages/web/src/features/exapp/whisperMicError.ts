/** getUserMedia が失敗した理由を、画面に出す文言へ分ける。 */
export const micStartError = (error: unknown): string => {
  const name =
    error instanceof DOMException
      ? error.name
      : typeof error === 'object' && error !== null && 'name' in error
        ? String((error as { name?: unknown }).name ?? '')
        : '';
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError' || name === 'SecurityError') {
    return 'マイクの使用が許可されていません。ブラウザのサイト許可を確認してください。';
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return 'マイクが見つかりません。入力デバイスを確認してください。';
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return 'マイクが他のソフトで使用中です。ほかのアプリを終了してから再度お試しください。';
  }
  return 'マイクを利用できません。ブラウザの許可を確認してください。';
};
