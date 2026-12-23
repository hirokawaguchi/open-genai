"""公用文点検の入力エラー。"""

from __future__ import annotations


class KouyoubunError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
