// SPDX-License-Identifier: AGPL-3.0-only

const upstreamListUrl = 'https://raw.githubusercontent.com/ibisjp/ibis-office/main/docs/font-list.txt';

export async function fetchFontList(url: string, moduleUrl: string, fetcher = fetch): Promise<string> {
  const local = url === upstreamListUrl;
  const listUrl = local ? new URL('./font-list.txt', moduleUrl).href : url;
  const response = await fetcher(listUrl, { cache: 'no-cache' });
  if (!response.ok) throw new Error(`${listUrl}: ${response.status}`);
  const text = await response.text();
  if (!local) return text;

  // ibisOffice still knows the upstream list URL, so resolve the packaged
  // entries here against the URL we actually fetched.
  return text.split('\n').map((line) => {
    if (!line.trim() || line.trimStart().startsWith('#')) return line;
    const entry = JSON.parse(line) as { url: string; license_url?: string };
    entry.url = new URL(entry.url, listUrl).href;
    if (entry.license_url) entry.license_url = new URL(entry.license_url, listUrl).href;
    return JSON.stringify(entry);
  }).join('\n');
}
