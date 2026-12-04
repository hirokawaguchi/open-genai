import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { fetchFontList } from './font-list.ts';

const upstreamList = 'https://raw.githubusercontent.com/ibisjp/ibis-office/main/docs/font-list.txt';
const moduleUrl = 'https://example.jp/office-ui/main.js';

test('default setup keeps existing fonts and resolves the two mirrors under /office-ui/', async () => {
  const catalog = await readFile(new URL('./font-list.txt', import.meta.url), 'utf8');
  const text = await fetchFontList(upstreamList, moduleUrl, async (url, options) => {
    assert.equal(url, 'https://example.jp/office-ui/font-list.txt');
    assert.equal(options.cache, 'no-cache');
    return new Response(catalog);
  });
  const entries = text.split('\n').filter((line) => line && !line.startsWith('#')).map(JSON.parse);
  assert.deepEqual(entries.map(({ id }) => id), [
    'IPAmjMincho', 'ACGJMincho', 'BIZUDGothic', 'BIZUDMincho', 'NotoSansCJKkr', 'NotoSerifCJKkr',
  ]);
  assert.equal(entries[2].url, 'https://ibisjp.github.io/ibis-office/fonts/BIZUDGothic/BIZUDGothic-Regular.ttf');
  for (const [entry, size] of [[entries[4], 16_433_112], [entries[5], 24_539_640]]) {
    assert.equal(entry.url, `https://example.jp/office-ui/fonts/${entry.file}`);
    assert.equal(entry.license_url, 'https://example.jp/office-ui/fonts/OFL.txt');
    assert.equal(entry.size, size);
    assert.match(entry.sha256, /^[0-9a-f]{64}$/);
  }
});

test('host-provided lists and other resources keep their URL and contents', async () => {
  const custom = 'https://example.jp/another-editor/font-list.txt';
  const body = '{"url":"relative.woff"}\n';
  assert.equal(await fetchFontList(custom, moduleUrl, async (url) => {
    assert.equal(url, custom);
    return new Response(body);
  }), body);
});

test('a failed local list is reported instead of falling back to the mutable upstream list', async () => {
  let requests = 0;
  await assert.rejects(fetchFontList(upstreamList, moduleUrl, async () => {
    requests++;
    return new Response(null, { status: 404 });
  }), /example\.jp\/office-ui\/font-list\.txt: 404/);
  assert.equal(requests, 1);
});
