"""保育所入所選考の入力エラー。"""

from __future__ import annotations


class HoikuError(Exception):
    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
