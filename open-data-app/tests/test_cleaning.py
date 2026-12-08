import csv
import hashlib
import importlib.util
import io
import sys
import zipfile
from datetime import date, datetime, time
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.utils.datetime import MAC_EPOCH
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import cleaning
from app.cleaning import CleaningOptions, inspect_cleaning


def _asset(tmp_path, contents, *, kind="csv", columns=None):
    raw = contents.encode("utf-8") if isinstance(contents, str) else contents
    path = tmp_path / "source"  # Catalog snapshots are content-addressed, not extension-addressed.
    path.write_bytes(raw)
    return {
        "id": "test-resource",
        "datasetId": "test-dataset",
        "title": "架空の公開データ",
        "format": kind,
        "version": "2026-01",
        "sourceUrl": "https://example.jp/data/resource",
        "updatedAt": "2026-01-01",
        "acquiredAt": "2026-01-02T00:00:00Z",
        "license": "CC0-1.0",
        "path": path,
        "sha256": hashlib.sha256(raw).hexdigest(),
        # This flag belongs to the catalog's separate aggregation workflow.
        "analysisEnabled": False,
        "columns": columns or [],
    }


def _xlsx(tmp_path, workbook, *, columns=None):
    stream = io.BytesIO()
    workbook.save(stream)
    workbook.close()
    return _asset(tmp_path, stream.getvalue(), kind="xlsx", columns=columns)


def _rows(output):
    assert output is not None
    return list(csv.reader(io.StringIO(output.decode("utf-8"), newline="")))


def _issues(preview):
    return {item["code"]: item for item in preview["issues"]}


def _changes(preview):
    return {item["code"]: item["count"] for item in preview["changes"]}


def _preview(asset, **options):
    return inspect_cleaning(asset, CleaningOptions(**options), score=False)


def test_positions_and_blank_handling_preserve_lexical_values(tmp_path):
    original = '資料注記\n番号,番号,備考\n000123,0,"複数\n行"\n,,\n\n000124,-3.50e-2, \n'
    asset = _asset(tmp_path, original)
    preview, output = _preview(asset, headerRow=2, renameColumns={"2": "値"}, dropBlankRows=True)
    expected = [["番号", "値", "備考"], ["000123", "0", "複数\n行"], ["000124", "-3.50e-2", " "]]
    assert preview["canExport"] is True
    assert preview["before"][0] == ["資料注記"]
    assert preview["before"][1] == ["番号", "番号", "備考"]
    assert preview["after"] == expected == _rows(output)
    assert preview["beforeRowCount"] == 6 and preview["afterRowCount"] == 3
    assert _issues(preview)["leading_rows_excluded"]["blocking"] is False
    assert preview["excludedNonBlankLeadingRows"] == 1
    assert _changes(preview) == {"exclude_leading_rows": 1, "rename_columns": 1, "drop_blank_rows": 2}
    assert preview["version"] == asset["version"]
    assert preview["sourceSha256"] == asset["sha256"]
    assert asset["path"].read_bytes() == original.encode()
    assert _preview(asset, headerRow=2, renameColumns={"2": "値"}, dropBlankRows=True)[1] == output


def test_blank_rows_stay_unmodified_by_default(tmp_path):
    asset = _asset(tmp_path, 'a,b\r\n\r\n,\r\n ,\r\n"x\ry",\r\n')
    preview, output = _preview(asset)
    assert preview["canExport"]
    assert _rows(output) == [["a", "b"], [], ["", ""], [" ", ""], ["x\ry", ""]]
    assert output == asset["path"].read_bytes()


def test_no_guessing_duplicate_or_missing_headers(tmp_path):
    asset = _asset(tmp_path, "id,ＩＤ,\n1,2,3\n")
    preview, output = _preview(asset)
    assert output is None and not preview["canExport"]
    assert set(_issues(preview)) == {"duplicate_column", "blank_column"}
    repaired, output = _preview(asset, renameColumns={"2": "別番号", "3": "値"})
    assert repaired["canExport"]
    assert _rows(output)[0] == ["id", "別番号", "値"]
    preview, output = _preview(asset, renameColumns={"4": "範囲外"})
    assert output is None and "invalid_column_position" in _issues(preview)


@pytest.mark.parametrize("options", [
    {"headerRow": 0}, {"headerRow": True}, {"headerRow": "1"}, {"encoding": "shift_jis"},
    {"renameColumns": {"名前": "値"}}, {"renameColumns": {"01": "値"}}, {"renameColumns": {"1": " "}},
    {"renameColumns": {"1": "\x00"}}, {"renameColumns": {"1": "\ud800"}}, {"normalize": True},
])
def test_options_reject_ambiguous_values(options):
    with pytest.raises(ValidationError):
        CleaningOptions(**options)


@pytest.mark.parametrize(("text", "options", "code"), [
    ("id,value\n001\n", {}, "ragged_row"),
    ('id,value\n001,"未終了\n', {}, "invalid_csv"),
    ("id,value\n001,観測\x00値\n", {}, "invalid_csv_control"),
    ("id,value\n1,2\n", {"headerRow": 3}, "header_out_of_range"),
    ("id,value\n1,2\n", {"sheet": "データ"}, "invalid_sheet"),
])
def test_invalid_csv_does_not_emit_output(tmp_path, text, options, code):
    preview, output = _preview(_asset(tmp_path, text), **options)
    assert not preview["canExport"] and output is None
    assert _issues(preview)[code]["blocking"]


def test_explicit_cp932_output_is_strict_utf8_without_bom(tmp_path):
    original = "番号,自治体\n0012,試験市\n".encode("cp932")
    asset = _asset(tmp_path, original)
    preview, output = _preview(asset)
    assert output is None and "invalid_encoding" in _issues(preview)
    preview, output = _preview(asset, encoding="cp932")
    assert preview["inputEncoding"] == "cp932"
    assert _changes(preview) == {"convert_encoding": 1}
    assert output == "番号,自治体\r\n0012,試験市\r\n".encode()
    assert asset["path"].read_bytes() == original


def test_bom_is_not_a_column_character(tmp_path):
    asset = _asset(tmp_path, b"\xef\xbb\xbfid\n001\n")
    preview, output = _preview(asset)
    assert _changes(preview) == {"remove_utf8_bom": 1} and output == b"id\r\n001\r\n"
    preview, output = _preview(asset, encoding="cp932")
    assert output is None and "invalid_encoding" in _issues(preview)


@pytest.mark.parametrize("value", ["=1+1", " \t+SUM(1)", "@SUM(1)", "-2+3", "\ufeff＝1+1", "\u200b＠F()"])
def test_formula_like_text_is_not_escaped_or_exported(tmp_path, value):
    asset = _asset(tmp_path, f"id,value\n001,{value}\n")
    preview, output = _preview(asset)
    assert output is None and not preview["canExport"]
    assert preview["after"][1][1] == value
    assert _issues(preview)["csv_formula_like"]["location"] == "行 2・列 2"


def test_formula_check_covers_renames_and_original_row_coordinates(tmp_path):
    asset = _asset(tmp_path, "id,value\n,\n0005,=1\n")
    preview, output = _preview(asset, dropBlankRows=True, renameColumns={"2": " @BAD"})
    assert output is None
    assert [issue["location"] for issue in preview["issues"] if issue["code"] == "csv_formula_like"] == [
        "行 1・列 2", "行 3・列 2"
    ]


def test_source_binding_rejects_changed_or_unbound_file(tmp_path):
    asset = _asset(tmp_path, "id\n001\n")
    preview, output = _preview(asset)
    assert preview["canExport"] and output == b"id\r\n001\r\n"
    asset["path"].write_bytes(b"id\n002\n")
    preview, output = _preview(asset)
    assert output is None and not preview["before"] and "source_hash_mismatch" in _issues(preview)
    preview, output = _preview({**asset, "version": ""})
    assert output is None and "source_identity_missing" in _issues(preview)


def test_source_must_be_regular_file(tmp_path):
    asset = _asset(tmp_path, "id\n001\n")
    link = tmp_path / "link"
    link.symlink_to(asset["path"])
    preview, output = _preview({**asset, "path": link})
    assert output is None and "source_unavailable" in _issues(preview)


def test_xlsx_selection_dates_booleans_and_padded_identifiers(tmp_path):
    wb = Workbook()
    wb.epoch = MAC_EPOCH
    sheet = wb.active
    sheet.title = "表"
    sheet.append(["自治体番号", "保存済テキスト", "日付", "観測日時", "時刻", "有効", "値"])
    sheet.append([37, "000023", date(2026, 1, 2), datetime(2026, 1, 2, 12, 30), time(12, 30), True, -12.75])
    sheet["A2"].number_format = "000000"
    other = wb.create_sheet("別表")
    other.append(["備考"])
    other.append(["出力に含めない"])
    hidden = wb.create_sheet("非表示")
    hidden.sheet_state = "hidden"
    asset = _xlsx(tmp_path, wb, columns=[{"name": "自治体番号", "type": "string"}])
    original = asset["path"].read_bytes()
    preview, output = _preview(asset)
    assert output is None and preview["sheets"] == ["表", "別表"]
    assert "sheet_required" in _issues(preview)
    preview, output = _preview(asset, sheet="非表示")
    assert output is None and "invalid_sheet" in _issues(preview)
    preview, output = _preview(asset, sheet="表")
    assert preview["canExport"]
    assert _rows(output)[1] == [
        "000037", "000023", "2026-01-02", "2026-01-02T12:30:00", "12:30:00", "TRUE", "-12.75"
    ]
    assert _changes(preview) == {
        "exclude_other_sheets": 2, "xlsx_to_csv": 1, "convert_date": 3,
        "convert_boolean": 1, "preserve_zero_padding": 1,
    }
    assert asset["path"].read_bytes() == original


def test_explicit_iso_temporals_preserve_microseconds(tmp_path):
    wb = Workbook(iso_dates=True)
    sheet = wb.active
    sheet.append(["日付", "時刻"])
    sheet.append([datetime(2026, 1, 2, 12, 30, 0, 123000), time(12, 30, 0, 456000)])
    preview, output = _preview(_xlsx(tmp_path, wb))
    assert preview["canExport"]
    assert _rows(output)[1] == ["2026-01-02T12:30:00.123000", "12:30:00.456000"]


def test_xlsx_numeric_lexeme_is_not_rounded_through_a_python_float(tmp_path):
    wb = Workbook()
    wb.active.append(["測定値"])
    wb.active.append([15.25])
    asset = _xlsx(tmp_path, wb)
    stream = io.BytesIO()
    with zipfile.ZipFile(asset["path"]) as original, zipfile.ZipFile(stream, "w") as updated:
        for name in original.namelist():
            contents = original.read(name)
            if name == "xl/worksheets/sheet1.xml":
                assert b">15.25<" in contents
                contents = contents.replace(b">15.25<", b">15.250000000000001<")
            updated.writestr(name, contents)
    preview, output = _preview(_asset(tmp_path, stream.getvalue(), kind="xlsx"))
    assert preview["canExport"]
    assert _rows(output)[1] == ["15.250000000000001"]


@pytest.mark.parametrize(("feature", "code"), [
    ("default_width", None),
    ("unused_styled_columns", None),
    ("display_style", "xlsx_unsupported_sheet"),
    ("hidden_columns", "xlsx_hidden_cells"),
    ("merged_cells", "xlsx_merged_cells"),
    ("actual_far_cell", "input_limit"),
    ("column_setting_outside_excel", "invalid_xlsx"),
])
def test_xlsx_full_width_column_settings_do_not_expand_data(tmp_path, feature, code):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["名称", "個数"])
    sheet.append(["試用", 5])
    start = "C" if feature == "unused_styled_columns" else "B"
    sheet.column_dimensions.group(start, "XFD", outline_level=0, hidden=feature == "hidden_columns")
    if feature in ("unused_styled_columns", "display_style"):
        sheet.column_dimensions[start].number_format = '0"人"'
    elif feature == "merged_cells":
        sheet.merge_cells("A1:B1")
    elif feature == "actual_far_cell":
        sheet.cell(2, cleaning.MAX_COLUMNS + 1, 10)
    elif feature == "column_setting_outside_excel":
        sheet.column_dimensions["B"].max += 1
    preview, output = _preview(_xlsx(tmp_path, wb))
    if code:
        assert not preview["canExport"] and output is None
        assert _issues(preview)[code]["blocking"]
    else:
        assert preview["canExport"]
        assert _rows(output) == [["名称", "個数"], ["試用", "5"]]


@pytest.mark.parametrize(("variant", "code"), [
    ("valid", None),
    ("external", "xlsx_unsupported_part"),
    ("non_print", "xlsx_unsupported_part"),
    ("missing_binary", "invalid_xlsx"),
    ("wrong_content_type", "invalid_xlsx"),
])
def test_xlsx_ignores_only_valid_internal_printer_settings(tmp_path, variant, code):
    wb = Workbook()
    wb.active.append(["名称", "個数"])
    wb.active.append(["試用", 5])
    asset = _xlsx(tmp_path, wb)
    stream = io.BytesIO()
    types_ns = "{http://schemas.openxmlformats.org/package/2006/content-types}"
    with zipfile.ZipFile(asset["path"]) as original, zipfile.ZipFile(stream, "w") as updated:
        for name in original.namelist():
            contents = original.read(name)
            if name == "xl/worksheets/sheet1.xml":
                root = ET.fromstring(contents)
                ET.SubElement(root, cleaning._MAIN_NS + "pageSetup", {cleaning._REL_ID: "rId1"})
                contents = ET.tostring(root)
            elif name == "[Content_Types].xml":
                root = ET.fromstring(contents)
                ET.SubElement(root, types_ns + "Default", {
                    "Extension": "bin",
                    "ContentType": "application/octet-stream" if variant == "wrong_content_type" else cleaning._PRINTER_TYPE,
                })
                contents = ET.tostring(root)
            updated.writestr(name, contents)
        link = {
            "Id": "rId1",
            "Type": cleaning._WORKSHEET_REL if variant == "non_print" else cleaning._PRINTER_REL,
            "Target": "../printerSettings/printerSettings1.bin",
        }
        if variant == "external":
            link.update(Target="https://example.jp/print.bin", TargetMode="External")
        root = ET.Element(cleaning._PACKAGE_REL_NS + "Relationships")
        ET.SubElement(root, cleaning._PACKAGE_REL_NS + "Relationship", link)
        updated.writestr("xl/worksheets/_rels/sheet1.xml.rels", ET.tostring(root))
        if variant != "missing_binary":
            updated.writestr("xl/printerSettings/printerSettings1.bin", b"\x00\x01\x02")
    preview, output = _preview(_asset(tmp_path, stream.getvalue(), kind="xlsx"))
    if code:
        assert output is None and _issues(preview)[code]["blocking"]
    else:
        assert preview["canExport"]
        assert not _issues(preview)["xlsx_printer_settings"]["blocking"]
        assert _rows(output) == [["名称", "個数"], ["試用", "5"]]


@pytest.mark.parametrize(("feature", "code"), [
    ("merged", "xlsx_merged_cells"),
    ("formula", "xlsx_formula"),
    ("literal_formula", "csv_formula_like"),
    ("hidden_row", "xlsx_hidden_cells"),
    ("hidden_column", "xlsx_hidden_cells"),
    ("notes", "xlsx_unsupported_part"),
    ("error", "xlsx_unsupported_cell"),
    ("unit_format", "xlsx_unsupported_format"),
    ("ambiguous_date", "xlsx_unsupported_format"),
    ("non_integer_padded", "xlsx_unsupported_format"),
    ("escaped_string", "xlsx_unsupported_text"),
    ("identifier", "xlsx_typed_identifier"),
    ("sparse_sheet", "input_limit"),
])
def test_xlsx_does_not_silently_discard_unsupported_information(tmp_path, feature, code):
    wb = Workbook()
    sheet = wb.active
    sheet.append(["番号", "値"])
    sheet.append(["001", 5])
    columns = None
    if feature == "merged":
        sheet.merge_cells("A1:B1")
    elif feature == "formula":
        sheet["B2"] = "=1+2"
    elif feature == "literal_formula":
        sheet["B2"] = "=立川"
        sheet["B2"].data_type = "s"
    elif feature == "hidden_row":
        sheet.row_dimensions[2].hidden = True
    elif feature == "hidden_column":
        sheet.column_dimensions["B"].hidden = True
    elif feature == "notes":
        sheet["B2"].comment = Comment("説明", "作成者")
    elif feature == "error":
        sheet["B2"] = "#DIV/0!"
    elif feature == "unit_format":
        sheet["B2"].number_format = '0"人"'
    elif feature == "ambiguous_date":
        sheet["B2"] = 60
        sheet["B2"].number_format = "yyyy-mm-dd"
    elif feature == "non_integer_padded":
        sheet["B2"] = 3.25
        sheet["B2"].number_format = "000"
    elif feature == "escaped_string":
        sheet["B2"] = "備考_x005F_"
    elif feature == "identifier":
        sheet["A2"] = 1
        columns = [{"name": "番号", "type": "string"}]
    elif feature == "sparse_sheet":
        sheet.cell(cleaning.MAX_ROWS + 1, 1, "データ")
    preview, output = _preview(_xlsx(tmp_path, wb, columns=columns))
    assert output is None and not preview["canExport"]
    assert _issues(preview)[code]["blocking"]


def test_resource_limits_apply_to_full_data_not_just_preview(tmp_path, monkeypatch):
    text = "id,value\n" + "".join(f"{row},abc\n" for row in range(24))
    asset = _asset(tmp_path, text)
    preview, output = _preview(asset)
    assert output and preview["previewTruncated"] and len(preview["after"]) == cleaning.PREVIEW_ROWS
    assert len(_rows(output)) == 25
    monkeypatch.setattr(cleaning, "MAX_ROWS", 24)
    preview, output = _preview(asset)
    assert output is None and "input_limit" in _issues(preview)
    monkeypatch.setattr(cleaning, "MAX_SOURCE_BYTES", 10)
    preview, output = _preview(asset)
    assert output is None and "input_limit" in _issues(preview)


def test_xlsx_high_expansion_zip_member_is_rejected(tmp_path):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("xl/workbook.xml", " " * 400_000)
    preview, output = _preview(_asset(tmp_path, stream.getvalue(), kind="xlsx"))
    assert output is None and "unsafe_xlsx_zip" in _issues(preview)


def test_xlsx_rejects_dtd_before_workbook_loading(tmp_path):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as archive:
        archive.writestr("xl/workbook.xml", '<!DOCTYPE workbook SYSTEM "https://example.jp/test.dtd"><workbook/>')
    preview, output = _preview(_asset(tmp_path, stream.getvalue(), kind="xlsx"))
    assert output is None and "unsafe_xlsx_xml" in _issues(preview)


def test_xlsx_expanded_text_and_csv_escaped_output_have_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(cleaning, "MAX_OUTPUT_BYTES", 20)
    wb = Workbook()
    sheet = wb.active
    sheet.append(["名称"])
    sheet.append(["日本語"])
    sheet.append(["日本語"])
    preview, output = _preview(_xlsx(tmp_path, wb))
    assert output is None and "input_limit" in _issues(preview)
    asset = _asset(tmp_path, 'id\n""""""""""""""""""""\n')
    preview, output = _preview(asset)
    assert output is None and "input_limit" in _issues(preview)


def test_missing_harunobu_does_not_fabricate_scores_or_block_export(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "harunobu", None)
    asset = _asset(tmp_path, "名称,値\n試験市,1\n")
    preview, output = inspect_cleaning(asset, CleaningOptions())
    assert output and preview["canExport"]
    assert preview["scores"]["status"] == "unavailable"
    assert preview["scores"]["before"] is None and preview["scores"]["after"] is None
    skipped, repeat = _preview(asset)
    assert repeat == output and skipped["scores"]["status"] == "skipped"


@pytest.mark.skipif(importlib.util.find_spec("harunobu") is None, reason="optional Harunobu dependency")
@pytest.mark.parametrize("kind", ["csv", "xlsx"])
def test_pinned_harunobu_scores_both_versions_with_cpu_rules(tmp_path, kind):
    rows = [["観測所", "回数"], ["試験市", 1], ["架空市", 2], ["例市", 3], ["見本市", 4]]
    if kind == "xlsx":
        wb = Workbook()
        for row in rows:
            wb.active.append(row)
        wb.active.column_dimensions.group("C", "XFD", outline_level=0)
        asset = _xlsx(tmp_path, wb)
    else:
        asset = _asset(tmp_path, "\n".join(f"{label},{value}" for label, value in rows) + "\n")
    preview, output = inspect_cleaning(asset, CleaningOptions(renameColumns={"2": "観測数"}))
    assert output and preview["canExport"]
    scores = preview["scores"]
    assert scores["status"] == "available" and not scores["ai"]
    assert scores["before"]["format"] == kind and scores["after"]["format"] == "csv"
    for version in ("before", "after"):
        assert scores[version]["tables"] >= 1
        assert scores[version]["levels"]["1"]["score"] in range(101)
