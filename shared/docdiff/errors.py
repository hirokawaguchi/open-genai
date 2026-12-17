class DocDiffError(Exception):
    """比較できない入力。status は API がそのまま返す。"""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.message = message
        self.status = status
