import csv
import datetime as dt
import os
import re
from pathlib import Path
from typing import Dict, Iterable, List, Tuple
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import numpy as np
try:
    import pymupdf
except ImportError:
    try:
        import fitz as pymupdf
    except ImportError:
        pymupdf = None

MAX_CONTEXT_SENTENCE_LENGTH = 1000

INVOICE_FIELD_ALIASES = {
    "Extended Selling": ["Revenue", "Sales", "Selling Amount"],
    "Extended Cost": ["Total Cost"],
    "Extended Margin": ["Profit", "Margin Dollars", "Gross Profit"],
    "Gross Margin %": ["Gross Margin Percent", "Margin Percent"],
    "Price": ["Unit Price", "Selling Price"],
    "Cost": ["Unit Cost"],
    "Date Shipped": ["Ship Date"],
    "Item": ["SKU", "Product Code"],
    "Description": ["Item Description", "Product Description"],
    "Customer Name": ["Customer", "Account Name"],
    "Customer Num": ["Customer Number", "Account Number"],
    "Vendor Invoice": ["Vendor Invoice Number"],
    "PO #": ["Purchase Order", "Purchase Order Number"],
}

DATE_FIELD_HINTS = {"date shipped", "order date", "ship date", "invoice date"}
XLSX_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


def _excel_serial_to_iso(value: str) -> str:
    raw = str(value).strip()
    if not raw:
        return ""
    try:
        numeric = float(raw)
    except ValueError:
        return raw
    days = int(numeric)
    base = dt.datetime(1899, 12, 30)
    converted = base + dt.timedelta(days=days)
    if 1900 <= converted.year <= 2100:
        return converted.date().isoformat()
    return raw


def _normalize_cell_value(header: str, value: str) -> str:
    text = str(value).strip()
    if not text:
        return ""
    if header.lower() in DATE_FIELD_HINTS:
        return _excel_serial_to_iso(text)
    return text


def _sanitize_id_component(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value.strip())[:80] or "unknown"


def _row_to_text(record: Dict[str, str], source_name: str, sheet_name: str, row_number: int) -> str:
    lines = [
        "Document Type: invoice line item.",
        f"Source File: {source_name}.",
        f"Worksheet: {sheet_name}.",
        f"Row Number: {row_number}.",
    ]

    invoice = record.get("Invoice", "")
    customer = record.get("Customer Name", "")
    item = record.get("Item", "")
    description = record.get("Description", "")
    if invoice or customer or item or description:
        summary_parts = [
            f"Invoice {invoice}" if invoice else "",
            f"for customer {customer}" if customer else "",
            f"item {item}" if item else "",
            description if description else "",
        ]
        summary = " ".join(part for part in summary_parts if part).strip()
        if summary:
            lines.append(f"Summary: {summary}.")

    for field, value in record.items():
        if not value:
            continue
        lines.append(f"{field}: {value}.")
        for alias in INVOICE_FIELD_ALIASES.get(field, []):
            lines.append(f"{alias}: {value}.")

    return "\n".join(lines)


def _chunk_text(chunkExtractor, text: str):
    chunks, chunk_starts, chunk_ends = chunkExtractor.chunk_single_doc(text)
    if chunks:
        return chunks, chunk_starts, chunk_ends
    return [text], [0], [len(text)]


def _iter_csv_records(file_path: Path) -> Iterable[Tuple[str, Dict[str, str], int]]:
    encodings = ["utf-8-sig", "utf-8", "latin-1"]
    last_error = None
    for encoding in encodings:
        try:
            with file_path.open("r", encoding=encoding, newline="") as handle:
                reader = csv.DictReader(handle)
                for row_number, row in enumerate(reader, start=2):
                    normalized = {
                        (key or "").strip(): _normalize_cell_value((key or "").strip(), value or "")
                        for key, value in row.items()
                    }
                    if any(normalized.values()):
                        yield "CSV", normalized, row_number
            return
        except UnicodeDecodeError as exc:
            last_error = exc
    raise last_error


def _xlsx_shared_strings(archive: ZipFile) -> List[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    root = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    shared = []
    for item in root.findall("main:si", XLSX_NS):
        text = "".join(node.text or "" for node in item.iterfind(".//main:t", XLSX_NS))
        shared.append(text)
    return shared


def _xlsx_sheets(archive: ZipFile) -> List[Tuple[str, str]]:
    workbook = ET.fromstring(archive.read("xl/workbook.xml"))
    rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
    rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels}
    sheets = []
    for sheet in workbook.findall("main:sheets/main:sheet", XLSX_NS):
        rel_id = sheet.attrib["{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"]
        sheets.append((sheet.attrib["name"], rel_map[rel_id]))
    return sheets


def _column_letters(cell_ref: str) -> str:
    match = re.match(r"([A-Z]+)", cell_ref or "")
    return match.group(1) if match else ""


def _column_index(cell_ref: str) -> int:
    letters = _column_letters(cell_ref)
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return max(index - 1, 0)


def _iter_xlsx_records(file_path: Path) -> Iterable[Tuple[str, Dict[str, str], int]]:
    with ZipFile(file_path) as archive:
        shared_strings = _xlsx_shared_strings(archive)
        for sheet_name, target in _xlsx_sheets(archive):
            sheet_path = target if target.startswith("xl/") else f"xl/{target}"
            sheet_root = ET.fromstring(archive.read(sheet_path))
            headers = None
            for row in sheet_root.findall(".//main:sheetData/main:row", XLSX_NS):
                row_number = int(row.attrib.get("r", "0"))
                values_by_index: Dict[int, str] = {}
                for cell in row.findall("main:c", XLSX_NS):
                    cell_index = _column_index(cell.attrib.get("r", ""))
                    value_type = cell.attrib.get("t")
                    value_node = cell.find("main:v", XLSX_NS)
                    inline_node = cell.find("main:is", XLSX_NS)
                    value = ""
                    if value_type == "s" and value_node is not None:
                        value = shared_strings[int(value_node.text)]
                    elif value_type == "inlineStr" and inline_node is not None:
                        value = "".join(node.text or "" for node in inline_node.iterfind(".//main:t", XLSX_NS))
                    elif value_node is not None:
                        value = value_node.text or ""
                    values_by_index[cell_index] = value.strip()

                if not values_by_index:
                    continue

                max_index = max(values_by_index)
                row_values = [values_by_index.get(idx, "").strip() for idx in range(max_index + 1)]
                if headers is None:
                    headers = row_values
                    continue

                record = {}
                for idx, header in enumerate(headers):
                    header_name = str(header).strip()
                    if not header_name:
                        continue
                    cell_value = row_values[idx] if idx < len(row_values) else ""
                    record[header_name] = _normalize_cell_value(header_name, cell_value)

                if any(record.values()):
                    yield sheet_name, record, row_number


def _iter_structured_records(file_path: Path) -> Iterable[Tuple[str, str]]:
    if file_path.suffix.lower() == ".csv":
        iterator = _iter_csv_records(file_path)
    else:
        iterator = _iter_xlsx_records(file_path)

    for sheet_name, record, row_number in iterator:
        invoice = _sanitize_id_component(record.get("Invoice", "invoice"))
        customer = _sanitize_id_component(record.get("Customer Name", "customer"))
        record_id = f"{file_path.name}::{sheet_name}::row-{row_number}::{invoice}::{customer}"
        yield record_id, _row_to_text(record, file_path.name, sheet_name, row_number)

def load_process_data_chunks(embedModel, chunkExtractor, doc_path):
    all_chunks = []
    all_ids = []
    all_embeds = []
    all_chunk_locs = []

    # load all files in the doc_path directory to get all chunks
    all_file_data = {}  # dict of  `file_name`  and  `its data`
    for file in os.listdir(doc_path):
        print("Processing file: ", file)
        file_path = Path(doc_path) / file
        if file.endswith(".pdf"):
            if pymupdf is None:
                raise ImportError("PyMuPDF is required to load PDF files. Install `PyMuPDF` or remove PDF files from the dataset path.")
            doc = pymupdf.open(file_path)
            all_data = chr(12).join([page.get_text("text") for page in doc])
            all_file_data[file] = all_data
            chunks, chunk_starts, chunk_ends = _chunk_text(chunkExtractor, all_data)
            chunks = np.array(chunks)
            chunk_starts = np.array(chunk_starts)
            chunk_ends = np.array(chunk_ends)
            chunk_lens = chunk_ends - chunk_starts
            embeddings = embedModel.calculate_embeddings(chunks)

            all_chunks.extend(chunks)
            all_ids.extend([file] * len(chunks))
            all_embeds.extend(embeddings)
            for start, end, LEN in zip(chunk_starts, chunk_ends, chunk_lens):
                all_chunk_locs.append((file, int(start), int(LEN)))

        elif file.endswith(".txt"):
            with open(file_path, "r") as f:
                all_data = f.read()
            all_file_data[file] = all_data
            chunks, chunk_starts, chunk_ends = _chunk_text(chunkExtractor, all_data)
            chunks = np.array(chunks)
            chunk_starts = np.array(chunk_starts)
            chunk_ends = np.array(chunk_ends)
            chunk_lens = chunk_ends - chunk_starts
            embeddings = embedModel.calculate_embeddings(chunks)

            all_chunks.extend(chunks)
            all_ids.extend([file] * len(chunks))
            all_embeds.extend(embeddings)
            for start, end, LEN in zip(chunk_starts, chunk_ends, chunk_lens):
                all_chunk_locs.append((file, int(start), int(LEN)))

        elif file.endswith(".xlsx") or file.endswith(".csv"):
            row_count = 0
            for record_id, record_text in _iter_structured_records(file_path):
                row_count += 1
                all_file_data[record_id] = record_text
                chunks, chunk_starts, chunk_ends = _chunk_text(chunkExtractor, record_text)
                chunks = np.array(chunks)
                chunk_starts = np.array(chunk_starts)
                chunk_ends = np.array(chunk_ends)
                chunk_lens = chunk_ends - chunk_starts
                embeddings = embedModel.calculate_embeddings(chunks)

                all_chunks.extend(chunks)
                all_ids.extend([record_id] * len(chunks))
                all_embeds.extend(embeddings)

                for start, end, LEN in zip(chunk_starts, chunk_ends, chunk_lens):
                    all_chunk_locs.append((record_id, int(start), int(LEN)))
            print(f"Loaded {row_count} structured records from {file}")
        else:
            print("Not supported yet, skip!")

    all_chunks = np.array(all_chunks)
    all_ids = np.array(all_ids)
    all_embeds = np.array(all_embeds)

    return all_file_data, all_chunks, all_ids, all_embeds, all_chunk_locs
