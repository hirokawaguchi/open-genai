"""ICS 取得先の検査。

ループバック、リンクローカル、クラウドのメタデータへは出さない。
プライベートアドレスは CALENDAR_ALLOW_PRIVATE=1 のときだけ許可する。
名前解決した全アドレスを見て、最初のアドレスへ接続を固定する。
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

_BLOCKED_NAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata",
    "metadata.google.internal",
    "host.docker.internal",
}
_SHARED = ipaddress.ip_network("100.64.0.0/10")


class CalendarBlocked(Exception):
    """接続先がカレンダーの取得先として使えない。"""


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes"}


def allow_private() -> bool:
    return _flag("CALENDAR_ALLOW_PRIVATE")


def allow_loopback() -> bool:
    return _flag("CALENDAR_ALLOW_LOOPBACK")


def _normalize_host(host: str) -> str:
    text = (host or "").strip().lower().rstrip(".")
    if not text or len(text) > 253:
        raise CalendarBlocked("ホスト名が不正です")
    if any(ch in text for ch in " \t\r\n/\\@#?"):
        raise CalendarBlocked("ホスト名が不正です")
    if "://" in text:
        raise CalendarBlocked("ホスト名が不正です")
    try:
        text = text.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise CalendarBlocked("ホスト名が不正です") from exc
    if text in _BLOCKED_NAMES or text.endswith(".localhost"):
        raise CalendarBlocked("この宛先には接続できません")
    return text


def _as_ip(ip_str: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    ip = ipaddress.ip_address(ip_str)
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def assert_ip_allowed(ip_str: str) -> None:
    """解決済み IP がカレンダーの取得先としてよいか。"""
    try:
        ip = _as_ip(ip_str)
    except ValueError as exc:
        raise CalendarBlocked("この宛先には接続できません") from exc
    if ip.is_unspecified or ip.is_multicast:
        raise CalendarBlocked("この宛先には接続できません")
    if ip.is_link_local:
        raise CalendarBlocked("この宛先には接続できません")
    if ip.is_loopback:
        if not allow_loopback():
            raise CalendarBlocked("この宛先には接続できません")
        return
    shared = isinstance(ip, ipaddress.IPv4Address) and ip in _SHARED
    if shared or ip.is_private or ip.is_reserved:
        if not allow_private():
            raise CalendarBlocked("この宛先には接続できません")


def check_host(host: str, port: int) -> str:
    """ホストを検査し、接続に使う IP を返す。"""
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise CalendarBlocked("ポートが不正です")
    normalized = _normalize_host(host)
    try:
        ipaddress.ip_address(normalized)
    except ValueError:
        literal = False
    else:
        literal = True
    if literal:
        assert_ip_allowed(normalized)
        return str(_as_ip(normalized))
    try:
        infos = socket.getaddrinfo(normalized, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise CalendarBlocked("名前解決に失敗しました") from exc
    addrs = [info[4][0] for info in infos]
    if not addrs:
        raise CalendarBlocked("名前解決に失敗しました")
    for addr in addrs:
        assert_ip_allowed(addr)
    return str(_as_ip(addrs[0]))


def check_ics_url(url: str) -> tuple[str, str, int]:
    """ICS URL を検査し、(正規化 URL, ホスト, ポート) を返す。"""
    text = (url or "").strip()
    parsed = urlparse(text)
    if parsed.scheme not in {"http", "https"}:
        raise CalendarBlocked("http または https の URL を指定してください")
    if parsed.username or parsed.password:
        raise CalendarBlocked("URL に認証情報は含められません")
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    check_host(host, port)
    return text, host, port
