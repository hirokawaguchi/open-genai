"""マイクの WebSocket 握手は、Authorization なしでハンドラまで届く。"""

from pathlib import Path


def test_whisper_live_handshake_is_public() -> None:
    root = Path(__file__).resolve().parents[1]
    text = (root / "backend/app/main.py").read_text(encoding="utf-8")
    header, _, _rest = text.partition("PUBLIC_PATH_PREFIXES")
    assert '"/whisper/live"' in header
    assert '"/whisper/live/config"' not in header
