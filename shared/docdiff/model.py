from __future__ import annotations

from dataclasses import dataclass, field

from .normalize import fold_compat


# 画像の中身は比べない。読み順のこの位置に図がある、ということだけ残す。
IMAGE_MARK = "［画像］"


@dataclass
class Block:
    id: str
    kind: str  # heading | paragraph | list_item | table
    text: str
    level: int = 0
    grid: list[list[str]] | None = None
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    warning: str = ""
    key: str = ""
    images: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.text = fold_compat(self.text)
        if self.grid is not None:
            self.grid = [[fold_compat(cell) for cell in row] for row in self.grid]

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "kind": self.kind,
            "text": self.text,
            "level": self.level,
            "grid": self.grid,
            "page": self.page,
            "bbox": list(self.bbox) if self.bbox else None,
            "warning": self.warning,
            "images": self.images,
        }


@dataclass
class ReadResult:
    fmt: str
    blocks: list[Block] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    page_count: int = 0
    images: list[tuple[bytes, str] | None] = field(default_factory=list)
