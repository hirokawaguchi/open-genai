"""試験用カタログ API のレスポンス仕様。"""

from pydantic import BaseModel


class Source(BaseModel):
    title: str
    version: str
    sourceUrl: str
    updatedAt: str
    acquiredAt: str
    license: str


class CatalogResource(BaseModel):
    id: str
    title: str
    format: str
    hasFile: bool
    analysisEnabled: bool
    sourceUrl: str
    updatedAt: str
    acquiredAt: str
    license: str


class DatasetSummary(Source):
    id: str
    description: str
    category: str
    year: str
    resourceCount: int


class DatasetDetail(DatasetSummary):
    resources: list[CatalogResource]
    resourceOffset: int
    resourceLimit: int


class DatasetPage(BaseModel):
    items: list[DatasetSummary]
    total: int
    offset: int
    limit: int
    version: str


class NaturalSearchResult(BaseModel):
    items: list[DatasetSummary]
    queries: list[str]
    hasMore: bool
    version: str
