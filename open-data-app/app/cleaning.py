"""Reversible preview of catalogued source bytes; confirmation is handled by the service."""

import csv
import hashlib
import hmac
import io
import logging
import math
import os
import re
import stat
import unicodedata
import zipfile
import zlib
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Literal
from xml.etree import ElementTree as ET

from openpyxl import load_workbook
from openpyxl.cell.rich_text import CellRichText
from openpyxl.utils.cell import coordinate_to_tuple, range_boundaries
from openpyxl.utils.datetime import WINDOWS_EPOCH
from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_SOURCE_BYTES = 5 * 1024 * 1024
MAX_OUTPUT_BYTES = 8 * 1024 * 1024
MAX_ARCHIVE_BYTES = 16 * 1024 * 1024
MAX_XML_BYTES = 5 * 1024 * 1024
MAX_ZIP_ENTRIES = 128
MAX_ZIP_RATIO = 300
MAX_XML_ELEMENTS = 400_000
MAX_ROWS = 10_000
MAX_COLUMNS = 256
_XLSX_LAST_COLUMN = 16_384  # XFD, the end of the worksheet's column settings.
MAX_CELLS = 120_000
MAX_CELL_CHARS = 32_767
MAX_SHEETS = 20
MAX_SCORE_CELLS = 20_000
PREVIEW_ROWS = 20
PREVIEW_COLUMNS = 40
PREVIEW_CHARS = 240
MAX_ISSUES = 50
HARUNOBU_VERSION = "0.3.0"
HARUNOBU_REVISION = "bf1ae3fd587528cd4390454cb2d9e3dccab86e1e"

_MAIN_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_REL_ID = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"
_WORKSHEET_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet"
_PRINTER_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/printerSettings"
_PACKAGE_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
_PRINTER_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.printerSettings"
_XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"
_WORKBOOK_TYPE = re.compile(r"(?:spreadsheetml\.(?:sheet|template)\.main|ms-excel\.\w+\.macroEnabled\.main)", re.I)
_PART = re.compile(
    r"\[Content_Types\]\.xml|_rels/\.rels|docProps/(?:app|core)\.xml|"
    r"xl/(?:workbook|styles|sharedStrings)\.xml|xl/_rels/workbook\.xml\.rels|"
    r"xl/(?:worksheets/sheet|theme/theme)[1-9][0-9]*\.xml"
)
_SHEET_PART = re.compile(r"xl/worksheets/sheet[1-9][0-9]*\.xml")
_SHEET_RELS_PART = re.compile(r"xl/worksheets/_rels/(sheet[1-9][0-9]*\.xml)\.rels")
_PRINTER_PART = re.compile(r"xl/printerSettings/printerSettings[1-9][0-9]*\.bin")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
_BAD_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_INVALID_SHEET_NAME = re.compile(r"[\[\]:*?/\\]")
_XLSX_TEXT_ESCAPE = re.compile(r"_x[0-9a-f]{4}_|x005F_", re.IGNORECASE)
_ISO_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_ISO_TIME = r"[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
_XML_ISO_DATE = re.compile(rf"(?:{_ISO_DAY}(?:T{_ISO_TIME})?|{_ISO_TIME})")
_FORMULA_PREFIX = "=+-@"
_IGNORABLE_PREFIX = "\ufeff\u200b\u200c\u200d\u2060"
_LOGGER = logging.getLogger(__name__)


class CleaningOptions(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    sheet: str | None = Field(default=None, min_length=1, max_length=31)
    headerRow: int = Field(default=1, ge=1, le=MAX_ROWS)
    dropBlankRows: bool = False
    renameColumns: dict[str, str] = Field(default_factory=dict, max_length=MAX_COLUMNS)
    encoding: Literal["utf-8", "cp932"] | None = None

    @field_validator("renameColumns")
    @classmethod
    def validate_renames(cls, renames: dict[str, str]) -> dict[str, str]:
        for position, label in renames.items():
            if not re.fullmatch(r"[1-9][0-9]{0,2}", position) or int(position) > MAX_COLUMNS:
                raise ValueError("renameColumns のキーは 1 始まりの列番号です。")
            if not label.strip() or len(label) > MAX_CELL_CHARS or _BAD_CONTROL.search(label):
                raise ValueError("新しい列名は空欄や制御文字を含まない有効な文字列にしてください。")
            try:
                label.encode("utf-8")
            except UnicodeEncodeError as exc:
                raise ValueError("新しい列名に無効な Unicode 文字が含まれています。") from exc
        return renames


class _CannotClean(Exception):
    def __init__(self, code: str, message: str, location: str | None = None):
        super().__init__(message)
        self.code, self.message, self.location = code, message, location


@dataclass
class _Inspection:
    preview: dict
    blocked: bool = False
    omitted_issues: int = 0

    def issue(self, code: str, message: str, location: str | None = None, *, blocking: bool = True) -> None:
        self.blocked |= blocking
        if len(self.preview["issues"]) == MAX_ISSUES:
            self.omitted_issues += 1
            return
        item = {"code": code, "message": message, "blocking": blocking}
        if location is not None:
            item["location"] = location
        self.preview["issues"].append(item)

    def change(self, code: str, message: str, count: int) -> None:
        if count:
            self.preview["changes"].append({"code": code, "message": message, "count": count})

    def sample(self, key: str, rows: list[list[str]]) -> None:
        truncated = len(rows) > PREVIEW_ROWS
        sample = []
        for row in rows[:PREVIEW_ROWS]:
            truncated |= len(row) > PREVIEW_COLUMNS
            sample_row = []
            for value in row[:PREVIEW_COLUMNS]:
                truncated |= len(value) > PREVIEW_CHARS
                sample_row.append(value[:PREVIEW_CHARS] + "…" if len(value) > PREVIEW_CHARS else value)
            sample.append(sample_row)
        self.preview[key] = sample
        self.preview["previewTruncated"] |= truncated


def _limit(message: str = "ファイルが処理上限（サイズ、行数、列数、セル数）を超えています。") -> _CannotClean:
    return _CannotClean("input_limit", message)


def _source(asset: dict) -> tuple[bytes, str]:
    expected = asset.get("sha256")
    version = asset.get("version")
    if (not isinstance(version, str) or not version.strip() or not isinstance(expected, str)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", expected)):
        raise _CannotClean("source_identity_missing", "カタログに原本のバージョンと SHA-256 が必要です。")
    try:
        fd = os.open(Path(asset["path"]), os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as source:
            details = os.fstat(source.fileno())
            if not stat.S_ISREG(details.st_mode):
                raise _CannotClean("source_unavailable", "カタログの原本は通常のファイルではありません。")
            if details.st_size > MAX_SOURCE_BYTES:
                raise _limit()
            raw = source.read(MAX_SOURCE_BYTES + 1)
    except (OSError, KeyError, TypeError, ValueError):
        raise _CannotClean("source_unavailable", "カタログの原本を読み込めません。") from None
    if len(raw) > MAX_SOURCE_BYTES:
        raise _limit()
    actual = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(actual, expected.lower()):
        raise _CannotClean("source_hash_mismatch", "原本の SHA-256 がカタログと一致しません。")
    return raw, actual


def _read_csv(raw: bytes, options: CleaningOptions, state: _Inspection) -> list[list[str]]:
    if options.sheet is not None:
        raise _CannotClean("invalid_sheet", "CSV にはシートを指定できません。")
    encoding = options.encoding or "utf-8"
    bom = raw.startswith(b"\xef\xbb\xbf")
    try:
        if bom and encoding != "utf-8":
            raise _CannotClean("invalid_encoding", "UTF-8 BOM があるため CP932 を指定できません。")
        text = raw.decode("utf-8-sig" if bom else encoding)
    except UnicodeDecodeError:
        raise _CannotClean("invalid_encoding", "指定の文字コードで読めません。原本の文字コードを確認してください。") from None
    if _BAD_CONTROL.search(text):
        raise _CannotClean("invalid_csv_control", "CSV に未対応の制御文字が含まれています。")
    state.preview["inputEncoding"] = encoding
    rows = []
    cells = 0
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    try:
        for row in reader:
            cells += max(1, len(row))
            if len(rows) >= MAX_ROWS or len(row) > MAX_COLUMNS or cells > MAX_CELLS:
                raise _limit()
            if any(len(value) > MAX_CELL_CHARS for value in row):
                raise _limit("CSV のセルが文字数上限を超えています。")
            rows.append(row)
    except csv.Error:
        if reader.line_num and text:
            # The stdlib also raises here if its own per-field resource limit fires first.
            raise _CannotClean("invalid_csv", "CSV の引用符またはフィールドの長さを確認してください。",
                               f"物理行 {reader.line_num}") from None
        raise _CannotClean("invalid_csv", "CSV を読み込めません。") from None
    state.change("convert_encoding", "CSV の文字コードを CP932 から UTF-8 に変換します。", int(encoding == "cp932"))
    state.change("remove_utf8_bom", "UTF-8 の BOM を除きます。", int(bom))
    return rows


class _BoundedTree(ET.TreeBuilder):
    def __init__(self, budget: list[int]):
        super().__init__()
        self.budget = budget
        self.depth = 0

    def start(self, tag, attrs):
        self.budget[0] -= 1
        self.depth += 1
        if self.budget[0] < 0 or self.depth > 64:
            raise _limit("XLSX の XML が構造上限を超えています。")
        return super().start(tag, attrs)

    def end(self, tag):
        self.depth -= 1
        return super().end(tag)

    def doctype(self, name, pubid, system):
        raise _CannotClean("unsafe_xlsx_xml", "DTD を含む XLSX は処理できません。")


@dataclass
class _SheetScan:
    rows: int = 0
    cols: int = 0
    values: dict[str, str] = field(default_factory=dict)
    merges: list[str] = field(default_factory=list)
    printer_rel: str | None = None
    unsupported: bool = False


def _sheet_scan(root: ET.Element) -> _SheetScan:
    if root.tag != _MAIN_NS + "worksheet":
        raise ValueError("invalid worksheet namespace")
    scan = _SheetScan()
    row_nodes = root.findall(f"{_MAIN_NS}sheetData/{_MAIN_NS}row")
    if len(root.findall(_MAIN_NS + "sheetData")) != 1 or row_nodes != list(root.iter(_MAIN_NS + "row")):
        raise ValueError("invalid worksheet rows")
    for row_node in row_nodes:
        row = int(row_node.attrib["r"])
        if not scan.rows < row <= MAX_ROWS:
            raise _limit("XLSX の行番号が重複しているか上限を超えています。")
        scan.rows = row
        previous_col = 0
        for cell in row_node.findall(f"{_MAIN_NS}c"):
            coordinate = cell.attrib["r"]
            if not re.fullmatch(r"[A-Z]{1,3}[1-9][0-9]{0,4}", coordinate):
                raise ValueError("invalid cell coordinate")
            cell_row, col = coordinate_to_tuple(coordinate)
            if cell_row != row or not previous_col < col <= MAX_COLUMNS:
                raise _limit("XLSX のセル範囲が不正か上限を超えています。")
            previous_col = col
            scan.cols = max(scan.cols, col)
            cell_type = cell.attrib.get("t", "n")
            stored = cell.findtext(f"{_MAIN_NS}v")
            if cell_type in {"n", "d"}:
                if stored is not None:
                    scan.values[coordinate] = stored
            tags = [node.tag.removeprefix(_MAIN_NS) for node in cell]
            if (cell.attrib.keys() - {"r", "s", "t"} or cell_type not in {"n", "s", "b", "e", "str", "inlineStr", "d"}
                    or (cell_type == "b" and stored not in {"0", "1"})
                    or (cell_type == "s" and (stored is None or not re.fullmatch(r"[0-9]{1,6}", stored)))
                    or not re.fullmatch(r"[0-9]{1,6}", cell.attrib.get("s", "0"))
                    or len(tags) != len(set(tags)) or not set(tags) <= {"is", "f", "v"}
                    or ("is" in tags and (cell_type != "inlineStr" or len(tags) != 1))):
                scan.unsupported = True
    # Excel may serialize a default width/style through XFD even for a small table.
    # Column settings are one record per range; they do not expand the scanned cells.
    for dimensions in root.findall(f"{_MAIN_NS}cols/{_MAIN_NS}col"):
        left, right = int(dimensions.attrib["min"]), int(dimensions.attrib["max"])
        if not 1 <= left <= right <= _XLSX_LAST_COLUMN:
            raise ValueError("invalid worksheet column settings")
        if right > MAX_COLUMNS and left <= scan.cols and dimensions.get("style", "0") != "0":
            # A non-default column style covering used cells can change displayed values.
            scan.unsupported = True
    page_setup = root.find(_MAIN_NS + "pageSetup")
    if page_setup is not None:
        scan.printer_rel = page_setup.get(_REL_ID)
    for node in root.iter(_MAIN_NS + "mergeCell"):
        ref = node.attrib["ref"]
        left, top, right, bottom = range_boundaries(ref)
        if not (1 <= left <= right <= MAX_COLUMNS and 1 <= top <= bottom <= MAX_ROWS):
            raise _limit("XLSX の結合セルが処理上限を超えています。")
        # Never pass merges through to a reader that could expand overlapping ranges.
        scan.merges.append(ref)
    scan.unsupported |= any(
        next(root.iter(_MAIN_NS + name), None) is not None
        for name in (
            "autoFilter", "conditionalFormatting", "controls", "customSheetViews", "dataValidations",
            "drawing", "extLst", "hyperlinks", "legacyDrawing", "oleObjects", "phoneticPr", "rPh",
            "smartTags", "tableParts",
        )
    )
    return scan


def _printer_relationship(root: ET.Element) -> tuple[str, str]:
    # Accept only worksheet print settings, never generic sheet relationships.
    if root.tag != _PACKAGE_REL_NS + "Relationships" or len(root) != 1:
        raise _CannotClean("xlsx_unsupported_part", "未対応のシート参照を含む XLSX は処理できません。")
    link = root[0]
    target = link.get("Target", "")
    part = "xl/" + target[3:] if target.startswith("../") else target[1:] if target.startswith("/") else ""
    if (link.tag != _PACKAGE_REL_NS + "Relationship" or link.get("Type") != _PRINTER_REL
            or link.get("TargetMode", "Internal") != "Internal" or not _PRINTER_PART.fullmatch(part)):
        raise _CannotClean("xlsx_unsupported_part", "印刷設定以外のシート参照は処理できません。")
    return link.attrib["Id"], part


def _xlsx_package(raw: bytes) -> dict[str, _SheetScan]:
    scans = {}
    sheet_print_rels = {}
    printer_parts = set()
    workbook = rels = manifest = None
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        entries = archive.infolist()
        if len(entries) > MAX_ZIP_ENTRIES or sum(info.file_size for info in entries) > MAX_ARCHIVE_BYTES:
            raise _limit("XLSX の ZIP 展開サイズまたは項目数が上限を超えています。")
        seen = set()
        budget = [MAX_XML_ELEMENTS]
        for info in entries:
            name = info.filename
            if (name in seen or info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED)
                    or info.file_size > MAX_XML_BYTES or info.file_size > MAX_ZIP_RATIO * max(1, info.compress_size)):
                raise _CannotClean("unsafe_xlsx_zip", "XLSX の ZIP 構成が不正か展開上限を超えています。")
            seen.add(name)
            if info.is_dir() and name in {"_rels/", "docProps/", "xl/", "xl/_rels/", "xl/theme/", "xl/worksheets/"}:
                continue
            sheet_rels = _SHEET_RELS_PART.fullmatch(name)
            printer_part = _PRINTER_PART.fullmatch(name)
            if not (_PART.fullmatch(name) or sheet_rels or printer_part):
                raise _CannotClean("xlsx_unsupported_part", "注釈・画像・外部リンク等を含む未対応の XLSX 構成です。")
            with archive.open(info) as part:
                content = part.read(MAX_XML_BYTES + 1)
            if len(content) != info.file_size or len(content) > MAX_XML_BYTES:
                raise _limit("XLSX の XML サイズが不正か上限を超えています。")
            if printer_part:
                # Opaque print metadata is outside the CSV table. Do not decode it as XML.
                printer_parts.add(name)
                continue
            # Restrict XML to UTF-8 (optional BOM) before openpyxl sees it.
            decoded = content.decode("utf-8-sig")
            if "\x00" in decoded or re.search(r"""^<\?xml[^?]*encoding\s*=\s*['"](?!UTF-8['"]|UTF8['"])""",
                                               decoded, re.IGNORECASE):
                raise _CannotClean("unsafe_xlsx_xml", "UTF-8 以外の XLSX XML は処理できません。")
            root = ET.fromstring(decoded, parser=ET.XMLParser(target=_BoundedTree(budget)))
            if name.endswith(".rels") and any(node.attrib.get("TargetMode") == "External" for node in root):
                raise _CannotClean("xlsx_unsupported_part", "外部リンクを含む XLSX は処理できません。")
            if sheet_rels:
                sheet_print_rels["xl/worksheets/" + sheet_rels[1]] = _printer_relationship(root)
            if name == "xl/sharedStrings.xml" or _SHEET_PART.fullmatch(name):
                if any(node.text and _XLSX_TEXT_ESCAPE.search(node.text) for node in root.iter(_MAIN_NS + "t")):
                    raise _CannotClean("xlsx_unsupported_text", "Excel 固有のエスケープを含む文字列は安全に変換できません。")
            if name == "xl/sharedStrings.xml" and any(
                next(root.iter(_MAIN_NS + tag), None) is not None for tag in ("rPh", "phoneticPr", "extLst")
            ):
                raise _CannotClean("xlsx_unsupported_part", "ふりがな等の付加情報がある XLSX は処理できません。")
            if _SHEET_PART.fullmatch(name):
                if len(scans) == MAX_SHEETS:
                    raise _limit("XLSX のシート数が上限を超えています。")
                scans[name] = _sheet_scan(root)
            elif name == "xl/workbook.xml":
                workbook = root
            elif name == "xl/_rels/workbook.xml.rels":
                rels = root
            elif name == "[Content_Types].xml":
                manifest = root
    if workbook is None or rels is None or manifest is None or not scans:
        raise ValueError("worksheet parts not present")
    if ({part: scan.printer_rel for part, scan in scans.items() if scan.printer_rel is not None}
            != {part: rel_id for part, (rel_id, _) in sheet_print_rels.items()}
            or printer_parts != {target for _, target in sheet_print_rels.values()}):
        raise ValueError("invalid worksheet print settings references")
    if printer_parts:
        typed_parts = set()
        for node in manifest:
            part = node.get("PartName", "").removeprefix("/")
            if part in printer_parts:
                if node.get("ContentType") != _PRINTER_TYPE:
                    raise ValueError("invalid worksheet print settings content type")
                typed_parts.add(part)
        bin_defaults = {node.get("ContentType") for node in manifest if node.get("Extension", "").lower() == "bin"}
        if not bin_defaults <= {_PRINTER_TYPE} or (not bin_defaults and typed_parts != printer_parts):
            raise ValueError("invalid worksheet print settings content type")
    workbook_parts = [(node.attrib.get("ContentType"), node.attrib.get("PartName")) for node in manifest
                      if _WORKBOOK_TYPE.search(node.attrib.get("ContentType", ""))]
    if workbook_parts != [(_XLSX_TYPE, "/xl/workbook.xml")]:
        raise ValueError("invalid workbook part")
    if sum(max(1, scan.rows) * max(1, scan.cols) for scan in scans.values()) > MAX_CELLS:
        raise _limit("XLSX の表範囲がセル数上限を超えています。")
    targets = {}
    rel_ids = set()
    for rel in rels:
        rel_id = rel.attrib["Id"]
        if rel_id in rel_ids:
            raise ValueError("duplicate relationship")
        rel_ids.add(rel_id)
        if rel.attrib["Type"] != _WORKSHEET_REL:
            continue
        target = rel.attrib["Target"]
        # Standard absolute or workbook-relative worksheet paths only.
        targets[rel_id] = target[1:] if target.startswith("/") else "xl/" + target
    by_name = {}
    names = set()
    referenced = set()
    for sheet in workbook.findall(f"{_MAIN_NS}sheets/{_MAIN_NS}sheet"):
        name, part = sheet.attrib["name"], targets[sheet.attrib[_REL_ID]]
        key = name.casefold()
        if not 1 <= len(name) <= 31 or _INVALID_SHEET_NAME.search(name) or key in names or part in referenced:
            raise ValueError("invalid or duplicate sheet")
        names.add(key)
        by_name[name] = scans[part]
        referenced.add(part)
    if referenced != set(scans):
        raise ValueError("unreferenced sheet")
    return by_name


def _temporal(value, fmt: str, stored: str, epoch) -> str:
    pattern = fmt.lower().replace("\\-", "-").replace("\\ ", " ")
    if pattern != "general" and not re.fullmatch(r"[ymdhsm0/:\- .ap]+", pattern):
        raise ValueError("unsupported date format")
    if _NUMBER.fullmatch(stored) and len(stored) <= 64:
        serial = Decimal(stored)
        if (epoch == WINDOWS_EPOCH and 60 <= serial < 61) or serial < 0:
            raise ValueError("ambiguous Excel date")
        # Excel usually stores minute/second times as inexact binary fractions.
        # Do not silently round genuinely sub-millisecond data in openpyxl.
        milliseconds = serial * 86_400_000
        if abs(milliseconds - round(milliseconds)) > Decimal("0.005"):
            raise ValueError("sub-millisecond Excel date")
    elif _XML_ISO_DATE.fullmatch(stored):
        if "T" in stored:
            value = datetime.fromisoformat(stored)
        elif ":" in stored:
            value = time.fromisoformat(stored)
        else:
            value = date.fromisoformat(stored)
    else:
        raise ValueError("unsupported stored date")
    has_calendar = "y" in pattern and "m" in pattern and "d" in pattern
    has_clock = "h" in pattern and "m" in pattern
    if isinstance(value, datetime):
        if pattern != "general" and not has_calendar:
            raise ValueError("partial calendar format")
        if not has_clock and has_calendar and value.time() == time():
            return value.date().isoformat()
        return value.isoformat()
    if isinstance(value, time) and has_clock and not has_calendar:
        return value.isoformat()
    if type(value) is date and (has_calendar or pattern == "general"):
        return value.isoformat()
    raise ValueError("unsupported temporal value")


def _xlsx_value(cell, scan: _SheetScan, epoch, state: _Inspection, counts: Counter) -> str:
    value = cell.value
    if value is None:
        return ""
    location = f"{cell.parent.title}!{cell.coordinate}"
    if cell.data_type == "f":
        state.issue("xlsx_formula", "数式を計算・削除せずに CSV に移せません。", location)
        return value if isinstance(value, str) else "（未対応の数式）"
    if cell.data_type == "e" or isinstance(value, CellRichText):
        state.issue("xlsx_unsupported_cell", "Excel エラー値や書式付きの文字列を CSV に移せません。", location)
        return str(value)
    if isinstance(value, str):
        if len(value) > MAX_CELL_CHARS or _BAD_CONTROL.search(value) or _XLSX_TEXT_ESCAPE.search(value):
            state.issue("xlsx_unsupported_cell", "文字列に未対応の制御文字があるか、文字数が上限を超えています。", location)
        return value
    if isinstance(value, bool):
        counts["convert_boolean"] += 1
        return "TRUE" if value else "FALSE"
    stored = scan.values.get(cell.coordinate, "")
    try:
        if isinstance(value, (date, time)):
            text = _temporal(value, cell.number_format, stored, epoch)
            counts["convert_date"] += 1
            return text
        if (not isinstance(value, (int, float)) or not math.isfinite(value) or len(stored) > 64
                or not _NUMBER.fullmatch(stored) or (value == 0 and Decimal(stored) != 0)):
            raise ValueError("unsupported type")
        if re.fullmatch(r"0{1,32}", cell.number_format):
            number = Decimal(stored)
            if number != number.to_integral_value() or abs(number) > 999_999_999_999_999:
                raise ValueError("unsafe zero padding")
            counts["preserve_zero_padding"] += int(len(cell.number_format) > 1)
            return f"{int(number):0{len(cell.number_format) + int(number < 0)}d}"
        if cell.number_format not in {"General", "@"}:
            raise ValueError("unsupported number format")
        return stored
    except ValueError:
        state.issue("xlsx_unsupported_format", "値の型や表示書式（単位・桁・日付等）を安全に移せません。", location)
        return stored or str(value)


def _read_xlsx(raw: bytes, options: CleaningOptions, state: _Inspection) -> list[list[str]]:
    if options.encoding is not None:
        raise _CannotClean("invalid_encoding", "XLSX には文字コードを指定できません。")
    try:
        scans = _xlsx_package(raw)
        # openpyxl/Harunobu can otherwise expand merged spans before reading the table.
        if any(scan.merges for scan in scans.values()):
            raise _CannotClean("xlsx_merged_cells", "結合セルを含むブックは安全に変換できません。")
        if any(scan.unsupported for scan in scans.values()):
            raise _CannotClean("xlsx_unsupported_sheet", "未対応セル・リンク・入力規則・条件付き書式・フィルター等を含むブックは変換できません。")
        workbook = load_workbook(io.BytesIO(raw), data_only=False, keep_links=False, rich_text=True)
    except _CannotClean:
        raise
    except (OSError, ValueError, TypeError, KeyError, IndexError, OverflowError, AttributeError, SyntaxError,
            RuntimeError, zipfile.BadZipFile, zlib.error, ET.ParseError):
        raise _CannotClean("invalid_xlsx", "XLSX の構造が不正か、サポート対象外の形式です。") from None
    try:
        names = [sheet.title for sheet in workbook.worksheets if sheet.sheet_state == "visible"]
        state.preview["sheets"] = names
        if options.sheet is None and len(names) != 1:
            raise _CannotClean("sheet_required", "変換する表示シートを一つ指定してください。")
        name = options.sheet or names[0]
        if name not in names:
            raise _CannotClean("invalid_sheet", "指定されたシートは選択できません。")
        sheet = workbook[name]
        scan = scans[name]
        state.preview["sheet"] = name
        if scan.printer_rel:
            state.issue("xlsx_printer_settings", "CSV にはシートの印刷設定は含まれません。", name, blocking=False)
        if (sheet.sheet_format.zeroHeight or any(d.hidden or d.collapsed or d.height == 0 for d in sheet.row_dimensions.values())
                or any(d.hidden or d.collapsed or d.width == 0 for d in sheet.column_dimensions.values())):
            raise _CannotClean("xlsx_hidden_cells", "非表示または折りたたまれた行・列があるシートは変換できません。", name)
        omitted = len(workbook.worksheets) - 1
        if omitted:
            state.issue("xlsx_other_sheets", f"選択シート以外の {omitted} シートは CSV に含まれません。", blocking=False)
            state.change("exclude_other_sheets", "選択シート以外は CSV に含めません。", omitted)
        if not scan.rows or not scan.cols:
            return []
        counts: Counter = Counter()
        rows = []
        styled = 0
        content_bytes = 0
        for cells in sheet.iter_rows(min_row=1, min_col=1, max_row=scan.rows, max_col=scan.cols):
            row = []
            for cell in cells:
                if cell.value is not None and cell.has_style:
                    styled += 1
                value = _xlsx_value(cell, scan, workbook.epoch, state, counts)
                content_bytes += len(value.encode("utf-8"))
                if content_bytes > MAX_OUTPUT_BYTES:
                    raise _limit("XLSX の共有文字列を展開すると CSV の出力サイズ上限を超えます。")
                row.append(value)
            rows.append(row)
        if styled:
            state.issue("xlsx_formatting", "CSV には色・強調などのセル書式は含まれません。", blocking=False)
        state.change("xlsx_to_csv", "選択シートを UTF-8 CSV に変換します。", 1)
        state.change("convert_date", "Excel の日付・時刻を ISO 形式の文字列に変換します。", counts["convert_date"])
        state.change("convert_boolean", "Excel の真偽値を TRUE/FALSE に変換します。", counts["convert_boolean"])
        state.change("preserve_zero_padding", "Excel の単純なゼロ埋め表示を文字列として保持します。", counts["preserve_zero_padding"])
        _check_identifier_cells(asset_columns=state.preview["columns"], rows=rows, scan=scan, sheet=sheet,
                                header_row=options.headerRow, state=state)
        return rows
    finally:
        workbook.close()


def _check_identifier_cells(*, asset_columns: list, rows: list[list[str]], scan: _SheetScan, sheet,
                            header_row: int, state: _Inspection) -> None:
    if not 1 <= header_row <= len(rows):
        return
    labels = rows[header_row - 1]
    counts = Counter(labels)
    ids = {col.get("name") for col in asset_columns if isinstance(col, dict)
           and col.get("type") in ("id", "identifier", "code", "string", "text")
           and isinstance(col.get("name"), str)}
    for col, label in enumerate(labels, 1):
        if label not in ids or counts[label] != 1:
            continue
        for row in range(header_row + 1, scan.rows + 1):
            cell = sheet.cell(row, col)
            if cell.value is None or isinstance(cell.value, str):
                continue
            if cell.data_type == "n" and re.fullmatch(r"0{2,32}", cell.number_format):
                continue  # Checked and serialized as its exact displayed identifier.
            state.issue("xlsx_typed_identifier", "文字列・識別子列に Excel の非文字列値があり、元の表記を確認できません。",
                        f"{sheet.title}!{cell.coordinate}")
            break


def _formula_like(text: str) -> bool:
    normalized = unicodedata.normalize("NFKC", text)
    i = 0
    while i < len(normalized) and (normalized[i].isspace() or normalized[i] in _IGNORABLE_PREFIX):
        i += 1
    value = normalized[i:]
    return bool(value and value[0] in _FORMULA_PREFIX and not _NUMBER.fullmatch(value.rstrip()))


def _clean_rows(rows: list[list[str]], options: CleaningOptions, state: _Inspection) -> list[list[str]]:
    header_i = options.headerRow - 1
    if header_i >= len(rows):
        raise _CannotClean("header_out_of_range", "指定されたヘッダー行がありません。")
    if header_i:
        nonblank = sum(any(value != "" for value in row) for row in rows[:header_i])
        state.preview["excludedLeadingRows"] = header_i
        state.preview["excludedNonBlankLeadingRows"] = nonblank
        state.issue("leading_rows_excluded", f"指定ヘッダーより前の {header_i} 行（空でない {nonblank} 行）は CSV に含まれません。",
                    f"行 1–{header_i}", blocking=False)
        state.change("exclude_leading_rows", "指定ヘッダーより前の行を CSV の対象外にします。", header_i)
    header = list(rows[header_i])
    renamed = 0
    for position, label in options.renameColumns.items():
        column = int(position) - 1
        if column >= len(header):
            state.issue("invalid_column_position", "変更する列がヘッダーに存在しません。", f"列 {position}")
        elif label != header[column]:
            header[column] = label
            renamed += 1
    if not any(header):
        state.issue("empty_header", "選択行にヘッダーがありません。", f"行 {options.headerRow}")
    seen = set()
    for column, value in enumerate(header, 1):
        key = unicodedata.normalize("NFKC", value).strip().casefold()
        if not key:
            state.issue("blank_column", "空の列名は位置を指定して変更してください。", f"行 {options.headerRow}・列 {column}")
        elif key in seen:
            state.issue("duplicate_column", "重複または同等の列名は位置を指定して区別してください。", f"行 {options.headerRow}・列 {column}")
        seen.add(key)
    state.change("rename_columns", "指定された列名を変更します。", renamed)

    after = [header]
    removed = 0
    for row_number, row in enumerate(rows[header_i + 1:], options.headerRow + 1):
        blank = all(value == "" for value in row)
        if options.dropBlankRows and blank:
            removed += 1
            continue
        if row and len(row) != len(header):
            state.issue("ragged_row", "ヘッダーと列数が異なる行を安全に整列できません。", f"行 {row_number}")
        after.append(row)
    state.change("drop_blank_rows", "値がすべて空のデータ行を除きます。空白文字は残します。", removed)

    # Check the final CSV cells, with locations mapped to the original source.
    for row_number, row in enumerate([header, *rows[header_i + 1:]], options.headerRow):
        for column, value in enumerate(row, 1):
            if _formula_like(value):
                state.issue("csv_formula_like", "表計算ソフトで数式と解釈され得る値を変更せずに出力できません。",
                            f"行 {row_number}・列 {column}")
    return after


def _harunobu(raw: bytes, output: bytes, fmt: str, state: _Inspection) -> None:
    scores = state.preview["scores"]
    try:
        from harunobu import Config, __version__, analyze_sheet
        from harunobu.core.reader import read_workbook
        from harunobu.core.scorer import LevelScorer

        if __version__ != HARUNOBU_VERSION:
            raise RuntimeError("unsupported Harunobu version")
    except Exception:  # an optional dependency can fail to load for reasons beyond a missing import
        scores.update(status="unavailable", reason="harunobu_unavailable")
        return

    def measure(data: bytes, format_: str, selected_sheet: str | None = None, expected: str | None = None) -> dict:
        workbook = read_workbook(f"data.{format_}", io.BytesIO(data), max_rows=MAX_ROWS, max_cols=MAX_COLUMNS)
        if expected is not None:
            if workbook.encoding not in ({expected, "utf-8-sig"} if expected == "utf-8" else {expected}):
                raise ValueError("scorer detected a different encoding")
        sheet = workbook.get_sheet(selected_sheet) if selected_sheet else workbook.sheets[0]
        # This API only runs synchronous rule checks; no UI, LLM or suggestion pipeline.
        result = analyze_sheet(workbook=workbook, sheet=sheet, config=Config(mode="standard", enable_suggestions=False, strict=True))
        summary = LevelScorer().score_sheet_result(result)
        levels = {}
        for level, detail in sorted(summary.per_level.items()):
            serialized = detail.model_dump(mode="json", exclude={"failed_rules", "forced_zero_rules"})
            for key in ("failed_rules", "forced_zero_rules"):
                unique = {(rule.rule_id, rule.severity.value) for rule in getattr(detail, key)}
                serialized[key] = [{"rule_id": rule_id, "severity": severity} for rule_id, severity in sorted(unique)]
            levels[str(level)] = serialized
        return {
            "format": format_,
            "tables": len(result.tables),
            "levels": levels,
        }

    try:
        scores["before"] = measure(raw, fmt, state.preview["sheet"], state.preview["inputEncoding"])
        scores["after"] = measure(output, "csv", expected="utf-8")
        scores["status"] = "available"
    except Exception as exc:  # an optional score must never obstruct a safe export
        _LOGGER.warning("Harunobu scoring unavailable: %s", type(exc).__name__)
        scores.update(status="unavailable", reason="harunobu_failed")


def _write_csv(rows: list[list[str]]) -> bytes:
    output = io.BytesIO()
    line = io.StringIO(newline="")
    writer = csv.writer(line, lineterminator="\r\n")
    for row in rows:
        writer.writerow(row)
        encoded = line.getvalue().encode("utf-8")
        if output.tell() + len(encoded) > MAX_OUTPUT_BYTES:
            raise _limit("変換後の CSV が出力サイズ上限を超えています。")
        output.write(encoded)
        line.seek(0)
        line.truncate()
    return output.getvalue()


def inspect_cleaning(asset: dict, options: CleaningOptions, *, score: bool = True) -> tuple[dict, bytes | None]:
    """Inspect one approved local asset and return a bounded preview and safe candidate bytes."""
    fmt = str(asset.get("format", "")).lower()
    state = _Inspection({
        "assetId": asset.get("id"), "version": asset.get("version"), "sourceSha256": None,
        "canExport": False, "sheets": [], "sheet": None, "before": [], "after": [],
        "headerRow": options.headerRow,
        "beforeRowCount": 0, "afterRowCount": 0, "previewTruncated": False,
        "excludedLeadingRows": 0, "excludedNonBlankLeadingRows": 0,
        "inputEncoding": None, "outputEncoding": "utf-8",
        "issues": [], "changes": [], "omittedIssueCount": 0,
        "columns": asset.get("columns") or [],
        "scores": {
            "engine": "Harunobu", "version": HARUNOBU_VERSION, "revision": HARUNOBU_REVISION,
            "mode": "standard", "ai": False, "status": "blocked" if score else "skipped",
            "before": None, "after": None,
        },
    })
    output = None
    try:
        if fmt not in {"csv", "xlsx"}:
            raise _CannotClean("unsupported_format", "CSV と XLSX のみ対象です。")
        raw, state.preview["sourceSha256"] = _source(asset)
        before = _read_csv(raw, options, state) if fmt == "csv" else _read_xlsx(raw, options, state)
        state.sample("before", before)
        state.preview["beforeRowCount"] = len(before)
        after = _clean_rows(before, options, state)
        state.sample("after", after)
        state.preview["afterRowCount"] = len(after)
        if not state.blocked:
            output = _write_csv(after)
            state.preview["canExport"] = True
            if score:
                area = max(len(before), len(after)) * max(map(len, before), default=0)
                if area > MAX_SCORE_CELLS:
                    state.preview["scores"].update(status="unavailable", reason="scoring_limit")
                else:
                    _harunobu(raw, output, fmt, state)
    except _CannotClean as exc:
        state.issue(exc.code, exc.message, exc.location)
    state.preview["omittedIssueCount"] = state.omitted_issues
    return state.preview, output
