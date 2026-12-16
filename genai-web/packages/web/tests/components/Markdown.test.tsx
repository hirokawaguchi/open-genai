import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { Markdown } from '@/components/Markdown';

describe('Markdown のリンク', () => {
  it('http と https は指定した開き方に渡す', async () => {
    const onOpenLink = vi.fn();
    render(
      <Markdown onOpenLink={onOpenLink}>
        {'[出典](https://example.jp/article) と [頁内](#note)'}
      </Markdown>,
    );
    const user = userEvent.setup();
    await user.click(screen.getByRole('link', { name: '出典Webブラウザで開きます' }));
    expect(onOpenLink).toHaveBeenCalledWith('https://example.jp/article');
    await user.click(screen.getByRole('link', { name: '頁内' }));
    expect(onOpenLink).toHaveBeenCalledTimes(1);
  });
});
