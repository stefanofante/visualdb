"""Bounded local workbook inspection. Never instantiate Excel or follow links."""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import struct
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path

from defusedxml.ElementTree import fromstring
from openpyxl import load_workbook
from openpyxl.utils import coordinate_to_tuple, get_column_letter, range_boundaries

MAX_BYTES = 32 * 1024 * 1024
MAX_CELLS = 250_000
MAX_EXPANDED = 80 * 1024 * 1024


@dataclass(frozen=True)
class Cell:
    value: object = None
    formula: str = ""
    status: str = "blank"
    raw: str = ""
    display: str = ""
    format: str = ""


@dataclass
class Sheet:
    name: str
    hidden: bool = False
    cells: dict[str, Cell] = field(default_factory=dict)
    merged: list[str] = field(default_factory=list)
    tables: dict[str, str] = field(default_factory=dict)
    charts: list[list[str]] = field(default_factory=list)

    def regions(self):
        points = sorted(
            coordinate_to_tuple(a) for a, c in self.cells.items() if c.status != "blank"
        )
        lines = {}
        for r, c in points:
            lines.setdefault(r, set()).add(c)
        runs = []
        for r, cols in lines.items():
            if runs and r == runs[-1][-1] + 1:
                runs[-1].append(r)
            else:
                runs.append([r])
        for rows in runs:
            cols = sorted(set.union(*(lines[r] for r in rows)))
            start = prev = cols[0]
            for i in [*cols[1:], prev + 20000]:
                if i > prev + 1:
                    if rows[-1] > rows[0]:
                        yield f"{get_column_letter(start)}{rows[0]}:{get_column_letter(prev)}{rows[-1]}"
                    start = i
                prev = i


@dataclass
class Workbook:
    sha256: str
    calendar: int
    sheets: dict[str, Sheet] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)

    @property
    def macros(self):
        return any(
            x == "VBA" or x.startswith("XLM · ") or "vbaproject" in x.casefold()
            for x in self.warnings
        )

    def cell(self, address):
        sheet, coord = address.rsplit("!", 1)
        return self.sheets[sheet].cells.get(coord, Cell())


def rectangle(ref):
    c1, r1, c2, r2 = range_boundaries(ref)
    if (
        not all((r1, c1, r2, c2))
        or c2 < c1
        or r2 < r1
        or c2 > 16384
        or r2 > 1048576
        or (c2 - c1 + 1) * (r2 - r1 + 1) > MAX_CELLS
    ):
        raise ValueError(ref)
    return c1, r1, c2, r2


def _cell(value, fmt, formula="", raw="", status=None):
    if status is None:
        status = "blank" if value is None else "empty" if value == "" else "value"
    text = "" if value is None else str(value)
    if (
        status == "value"
        and isinstance(value, (Decimal, int, float))
        and not isinstance(value, bool)
    ):
        if re.fullmatch(r"0{2,30}", fmt) and int(value) == value:
            value = text = str(int(value)).zfill(len(fmt))
        elif re.fullmatch(r"(?:#,##)?0\.0{1,20}%?", fmt):
            text = format(
                value, f".{fmt.count('0') - 1}{'%' if fmt.endswith('%') else 'f'}"
            )
    return Cell(
        value, formula, status, raw or ("" if value is None else str(value)), text, fmt
    )


def inspect_file(path, cancel=None):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    return inspect_bytes(data, Path(path).suffix, cancel)


def _csv(data, sha, cancel):
    """Treat CSV input as literal UTF-8 fields. Types are chosen in the mapping."""
    import csv

    text = data.decode("utf-8-sig")
    if not text.strip() or "\x00" in text:
        raise ValueError("CSV")
    try:
        dialect = csv.Sniffer().sniff(text[:16384], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = csv.reader(io.StringIO(text, newline=""), dialect=dialect, strict=True)
    sheet = Sheet("CSV")
    width = 0
    for n, row in enumerate(rows, 1):
        if cancel:
            cancel.check()
        if n == 1:
            width = len(row)
        if not width or width > 512 or n * width > MAX_CELLS:
            raise ValueError("limit")
        if not row:
            continue
        if width != len(row):
            raise ValueError(f"CSV!{n} · {len(row)}/{width}")
        for i, v in enumerate(row, 1):
            sheet.cells[f"{get_column_letter(i)}{n}"] = _cell(v, "")
    return Workbook(sha, 0, {"CSV": sheet})


def inspect_bytes(data, suffix, cancel=None):
    if len(data) > MAX_BYTES:
        raise ValueError("limit")
    sha = hashlib.sha256(data).hexdigest()
    if suffix.lower() == ".csv":
        return _csv(data, sha, cancel)
    if suffix.lower() == ".xls" and data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        return _xls(data, sha, cancel)
    if suffix.lower() not in {".xlsx", ".xlsm"} or not data.startswith(b"PK"):
        raise ValueError("format")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            files = archive.infolist()
            if (
                len(files) > 4000
                or len(set(archive.namelist())) != len(files)
                or sum(f.file_size for f in files) > MAX_EXPANDED
                or any(
                    f.flag_bits & 1 or f.file_size > max(1000000, f.compress_size * 300)
                    for f in files
                )
            ):
                raise ValueError("limit")
            name_list = archive.namelist()
            warnings = [
                n
                for n in name_list
                if re.search(
                    r"vbaProject|externalLinks|connections.xml|queryTables|embeddings|activeX",
                    n,
                    re.IGNORECASE,
                )
            ]
            worksheets = {}
            count = 0
            for n in name_list:
                if cancel:
                    cancel.check()
                if not n.endswith((".xml", ".rels")):
                    continue
                raw = archive.read(n)
                if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
                    raise ValueError("xml")
                if n.endswith(".rels") and b'TargetMode="External"' in raw:
                    warnings.append(n)
                if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", n):
                    continue
                tree = fromstring(raw)
                cells = tree.findall(".//{*}c")
                count += len(cells)
                if count > MAX_CELLS:
                    raise ValueError("limit")
                mapping = {}
                for c in cells:
                    addr = c.attrib.get("r")
                    row, col = coordinate_to_tuple(addr)
                    if row > 1048576 or col > 16384:
                        raise ValueError("limit")
                    mapping[addr] = (
                        c.findtext("{*}v"),
                        c.attrib.get("t", "n"),
                        c.find("{*}f") is not None,
                    )
                for m in tree.findall(".//{*}mergeCell"):
                    a, b, x, y = rectangle(m.attrib["ref"])
                    count += (x - a + 1) * (y - b + 1)
                    if count > MAX_CELLS:
                        raise ValueError("limit")
                worksheets[n] = mapping
            relationships = fromstring(archive.read("xl/_rels/workbook.xml.rels"))
            macro_ids = {
                r.get("Id") for r in relationships
                if r.get("Type", "").casefold().endswith("macrosheet")
                or "macrosheets/" in r.get("Target", "").casefold()
            }
            if any(r.get("Type", "").casefold().endswith("/vbaproject") for r in relationships):
                if not any("vbaproject" in name.casefold() for name in warnings):
                    warnings.append("VBA")
            rels = {
                r.get("Id"): posixpath.normpath(
                    posixpath.join("xl", r.get("Target"))
                ).lstrip("/")
                for r in relationships
            }
            macros = {rels[key] for key in macro_ids}
            paths = {
                r.get("name"): rels[
                    next(v for k, v in r.attrib.items() if k.endswith("}id"))
                ]
                for r in fromstring(archive.read("xl/workbook.xml")).findall(
                    ".//{*}sheet"
                )
            }
            warnings.extend("XLM · " + name for name, path in paths.items() if path in macros)
        book = load_workbook(io.BytesIO(data), keep_links=False, rich_text=False)
        result = Workbook(
            sha, book.epoch.year if book.epoch.year == 1904 else 1900, warnings=warnings
        )
        for key, d in book.defined_names.items():
            result.names[key] = d.attr_text
        for ws in book.worksheets:
            if paths[ws.title] in macros:
                continue
            if cancel:
                cancel.check()
            sheet = Sheet(ws.title, ws.sheet_state != "visible")
            result.sheets[ws.title] = sheet
            sheet.merged = [str(r) for r in ws.merged_cells.ranges]
            sheet.tables = {t.name: t.ref for t in ws.tables.values()}
            for chart in ws._charts:
                tree = chart._write()
                sheet.charts.append(
                    [
                        el.text
                        for el in tree.iter()
                        if el.tag.split("}")[-1] == "f" and el.text
                    ]
                )
            for k, v in ws.defined_names.items():
                result.names[ws.title + "!" + k] = v.attr_text
            for index, (addr, (raw, typ, is_formula)) in enumerate(
                worksheets[paths[ws.title]].items()
            ):
                if cancel and index % 512 == 0:
                    cancel.check()
                c = ws[addr]
                fmt = c.number_format or ""
                formula = (
                    (getattr(c.value, "text", None) or str(c.value))
                    if is_formula
                    else ""
                )
                v = c.value
                status = None
                if typ == "e":
                    status = "error"
                    v = raw
                elif is_formula and not raw and typ != "str":
                    status = "uncached"
                    v = None
                elif typ in ("inlineStr", "str") and (v is None or is_formula):
                    v = raw or ""
                elif typ == "b":
                    v = raw == "1"
                elif typ == "n" and raw:
                    from openpyxl.styles.numbers import is_date_format
                    from openpyxl.utils.datetime import from_excel

                    if is_date_format(fmt):
                        if result.calendar == 1900 and 60 <= float(raw) < 61:
                            status = "date"
                            v = raw
                        else:
                            v = from_excel(float(raw), book.epoch)
                    else:
                        v = Decimal(raw)
                        if not v.is_finite() or abs(v.adjusted()) > 308:
                            raise ValueError(addr)
                        if v == v.to_integral() and v.as_tuple().exponent >= 0:
                            v = int(v)
                sheet.cells[addr] = _cell(
                    v, fmt, formula, "" if typ == "s" else raw or "", status
                )
        if not result.sheets:
            raise ValueError("sheets")
        return result
    except (KeyError, AttributeError, IndexError, zipfile.BadZipFile, TypeError) as exc:
        raise ValueError("format") from exc


def _xls_formula(book, tokens, size, row, col):
    """Decode a BIFF cell without modifying xlrd's process-wide parser."""
    from types import FunctionType

    from xlrd.formula import FMLA_TYPE_CELL, decompile_formula, get_cell_range_addr

    args = book, tokens, size, FMLA_TYPE_CELL, row, col
    try:
        text = decompile_formula(*args)
    except TypeError:
        # xlrd 2.x omits the origin for the tArea3d operand. Relative ranges
        # on other sheets still need the containing cell's row and column.
        def anchored(data, pos, bv, relative, browx=row, bcolx=col):
            return get_cell_range_addr(data, pos, bv, relative, browx, bcolx)

        decode = FunctionType(
            decompile_formula.__code__,
            {**decompile_formula.__globals__, "get_cell_range_addr": anchored},
            decompile_formula.__name__,
            decompile_formula.__defaults__,
        )
        text = decode(*args)
    # Excel stores IFERROR as a compatibility function in a legacy workbook.
    # Only unwrap that exact built-in at the top level, never an arbitrary add-in.
    prefix = "CALL_ADDIN(_xlfn.IFERROR,"
    if text and text.startswith(prefix):
        return "IFERROR(" + text[len(prefix):]
    return text


def _xls_sheet_warnings(data, offset, version):
    """BIFF BOUNDSHEET distinguishes XLM and VBA modules from chart sheets."""
    while offset + 4 <= len(data):
        code, size = struct.unpack_from("<HH", data, offset)
        offset += 4
        if code == 0x0A:
            break
        if code == 0x85 and size >= 7 and offset + size <= len(data):
            kind = data[offset + 5]
            if kind == 1:
                name = data[offset + 7 : offset + size]
                wide = version >= 80 and name and name[0] & 1
                if version >= 80:
                    name = name[1:]
                yield "XLM · " + name.decode("utf-16le" if wide else "latin1", "replace")
            elif kind == 6:
                yield "VBA"
        offset += size


def _xls(data, sha, cancel):
    import xlrd

    try:
        book = xlrd.open_workbook(
            file_contents=data, on_demand=True, formatting_info=True
        )
    except xlrd.XLRDError as exc:
        raise ValueError("xls") from exc
    result = Workbook(sha, 1904 if book.datemode else 1900)
    try:
        result.warnings.extend(_xls_sheet_warnings(book.mem, book.base, book.biff_version))
        if b"V\0B\0A\0" in data.upper() and "VBA" not in result.warnings:
            from xlrd.compdoc import CompDoc

            if any(entry.name.upper() == "VBA" for entry in CompDoc(data).dirlist):
                result.warnings.append("VBA")
        count = 0
        for index, name in enumerate(book.sheet_names()):
            if cancel:
                cancel.check()
            offset = book._sh_abs_posn[index]
            formulas = {}
            while offset + 4 <= len(book.mem):
                code, length = struct.unpack_from("<HH", book.mem, offset)
                offset += 4
                block = book.mem[offset : offset + length]
                offset += length
                if code == 0x0A:
                    break
                if code in {6, 0x0206, 0x0406} and length >= 22:
                    r, c = struct.unpack_from("<HH", block)
                    size = struct.unpack_from("<H", block, 20)[0]
                    try:
                        decoded = _xls_formula(book, block[22:], size, r, c)
                    except Exception:
                        decoded = None
                    formulas[r, c] = "=" + (decoded or "#UNSUPPORTED!")
                    if not decoded:
                        result.warnings.append(
                            f"{name}!{get_column_letter(c + 1)}{r + 1}"
                        )
                if code == 0x0200 and length >= 12:
                    last = struct.unpack_from("<I", block, 4)[0]
                    width = struct.unpack_from("<H", block, 10)[0]
                    if last * width > MAX_CELLS:
                        raise ValueError("limit")
            ws = book.sheet_by_index(index)
            count += ws.nrows * ws.ncols
            if count > MAX_CELLS:
                raise ValueError("limit")
            sheet = Sheet(name, bool(ws.visibility))
            result.sheets[name] = sheet
            sheet.merged = [
                f"{get_column_letter(c + 1)}{r + 1}:{get_column_letter(d)}{b}"
                for r, b, c, d in ws.merged_cells
            ]
            for r in range(ws.nrows):
                if cancel and not r % 256:
                    cancel.check()
                for c in range(ws.ncols):
                    cell = ws.cell(r, c)
                    addr = f"{get_column_letter(c + 1)}{r + 1}"
                    kind = cell.ctype
                    formula = formulas.get((r, c), "")
                    if kind == xlrd.XL_CELL_EMPTY and not formula:
                        continue
                    fmt = book.format_map[
                        book.xf_list[ws.cell_xf_index(r, c)].format_key
                    ].format_str
                    value = cell.value
                    raw = str(value)
                    status = None
                    if kind == xlrd.XL_CELL_ERROR:
                        status = "error"
                        value = xlrd.error_text_from_code.get(value, "#ERROR!")
                    elif kind in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                        value = None
                        status = "uncached" if formula else "blank"
                    elif kind == xlrd.XL_CELL_BOOLEAN:
                        value = bool(value)
                    elif kind == xlrd.XL_CELL_NUMBER:
                        value = (
                            int(value) if value.is_integer() else Decimal(str(value))
                        )
                    elif kind == xlrd.XL_CELL_DATE:
                        if not book.datemode and 60 <= value < 61:
                            status = "date"
                        else:
                            value = xlrd.xldate_as_datetime(value, book.datemode)
                            value = value.time() if cell.value < 1 else value
                    sheet.cells[addr] = _cell(value, fmt, formula, raw, status)
            book.unload_sheet(index)
        if not result.sheets:
            raise ValueError("sheets")
        for n in book.name_obj_list:
            try:
                if n.scope == -1:
                    key = n.name
                elif 0 <= n.scope < book.nsheets:
                    key = book.sheet_names()[n.scope] + "!" + n.name
                else:
                    result.warnings.append(n.name)
                    continue
                result.names[key] = n.result.text
            except AttributeError:
                result.warnings.append(n.name)
        return result
    finally:
        book.release_resources()
