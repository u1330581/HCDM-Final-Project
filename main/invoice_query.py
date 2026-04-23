import math
import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import pandas as pd


METRIC_ALIASES = {
    "revenue": "Extended Selling",
    "sales": "Extended Selling",
    "selling": "Extended Selling",
    "extended selling": "Extended Selling",
    "profit": "Extended Margin",
    "margin dollars": "Extended Margin",
    "extended margin": "Extended Margin",
    "gross profit": "Extended Margin",
    "cost": "Extended Cost",
    "extended cost": "Extended Cost",
    "quantity": "Quantity",
    "qty": "Quantity",
    "gross margin percent": "Gross Margin %",
    "gross margin %": "Gross Margin %",
    "margin percent": "Gross Margin %",
    "margin percentage": "Gross Margin %",
    "price": "Price",
}

GROUP_ALIASES = {
    "customer": "Customer Name",
    "customers": "Customer Name",
    "vendor": "Vendor",
    "vendors": "Vendor",
    "item": "Item",
    "items": "Item",
    "manufacturer": "Manufacturer",
    "manufacturers": "Manufacturer",
    "invoice": "Invoice",
    "invoices": "Invoice",
    "salesperson": "Name 1",
    "state": "State",
}

FILTER_COLUMNS = [
    "Customer Name",
    "Invoice",
    "Vendor",
    "Item",
    "Description",
    "Manufacturer",
    "State",
    "PO #",
]

NUMERIC_COLUMNS = [
    "Quantity",
    "Price",
    "Cost",
    "Extended Cost",
    "Extended Selling",
    "Extended Margin",
    "Gross Margin %",
]

XLSX_NS = {"main": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}


@dataclass
class InvoiceQueryResult:
    handled: bool
    answer: Optional[str] = None
    details: Optional[str] = None


def _normalize_text(value) -> str:
    text = str(value or "").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def _load_invoice_dataframe(doc_path: str) -> pd.DataFrame:
    frames: List[pd.DataFrame] = []
    for file_name in os.listdir(doc_path):
        file_path = os.path.join(doc_path, file_name)
        if file_name.lower().endswith(".xlsx"):
            try:
                workbook = pd.read_excel(file_path, sheet_name=None, engine="openpyxl")
                for sheet_name, frame in workbook.items():
                    temp = frame.copy()
                    temp["__source_file"] = file_name
                    temp["__sheet_name"] = sheet_name
                    frames.append(temp)
            except Exception:
                for sheet_name, frame in _read_xlsx_without_openpyxl(file_path).items():
                    temp = frame.copy()
                    temp["__source_file"] = file_name
                    temp["__sheet_name"] = sheet_name
                    frames.append(temp)
        elif file_name.lower().endswith(".csv"):
            temp = pd.read_csv(file_path)
            temp["__source_file"] = file_name
            temp["__sheet_name"] = "CSV"
            frames.append(temp)

    if not frames:
        return pd.DataFrame()

    df = pd.concat(frames, ignore_index=True)
    df = df.dropna(how="all")

    for column in NUMERIC_COLUMNS:
        if column in df.columns:
            df[column] = pd.to_numeric(df[column], errors="coerce")

    for column in df.columns:
        if df[column].dtype == object:
            df[column] = df[column].fillna("").astype(str).str.strip()

    return df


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


def _column_index(cell_ref: str) -> int:
    letters = re.match(r"([A-Z]+)", cell_ref or "")
    letters = letters.group(1) if letters else ""
    index = 0
    for char in letters:
        index = index * 26 + (ord(char) - ord("A") + 1)
    return max(index - 1, 0)


def _read_xlsx_without_openpyxl(file_path: str) -> Dict[str, pd.DataFrame]:
    dataframes: Dict[str, pd.DataFrame] = {}
    with ZipFile(file_path) as archive:
        shared_strings = _xlsx_shared_strings(archive)
        for sheet_name, target in _xlsx_sheets(archive):
            sheet_path = target if target.startswith("xl/") else f"xl/{target}"
            sheet_root = ET.fromstring(archive.read(sheet_path))
            rows: List[List[str]] = []

            for row in sheet_root.findall(".//main:sheetData/main:row", XLSX_NS):
                values_by_index: Dict[int, str] = {}
                for cell in row.findall("main:c", XLSX_NS):
                    idx = _column_index(cell.attrib.get("r", ""))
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
                    values_by_index[idx] = value

                if not values_by_index:
                    continue
                max_index = max(values_by_index)
                rows.append([values_by_index.get(i, "") for i in range(max_index + 1)])

            if not rows:
                continue
            headers = [str(value).strip() for value in rows[0]]
            normalized_rows = []
            for row_values in rows[1:]:
                row_dict = {}
                for idx, header in enumerate(headers):
                    if not header:
                        continue
                    row_dict[header] = row_values[idx] if idx < len(row_values) else ""
                normalized_rows.append(row_dict)
            dataframes[sheet_name] = pd.DataFrame(normalized_rows)

    return dataframes


def _detect_metric(query: str) -> Optional[str]:
    normalized = _normalize_text(query)
    for alias in sorted(METRIC_ALIASES, key=len, reverse=True):
        if alias in normalized:
            return METRIC_ALIASES[alias]
    return None


def _detect_group_by(query: str) -> Optional[str]:
    normalized = _normalize_text(query)
    patterns = [
        r"by ([a-z ]+)",
        r"per ([a-z ]+)",
        r"for each ([a-z ]+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, normalized)
        if not match:
            continue
        phrase = match.group(1).strip()
        for alias in sorted(GROUP_ALIASES, key=len, reverse=True):
            if phrase.startswith(alias):
                return GROUP_ALIASES[alias]
    for alias in sorted(GROUP_ALIASES, key=len, reverse=True):
        if f"top {alias}" in normalized or f"highest {alias}" in normalized:
            return GROUP_ALIASES[alias]
    return None


def _detect_operation(query: str) -> str:
    normalized = _normalize_text(query)
    if "average" in normalized or "avg" in normalized or "mean" in normalized:
        return "average"
    if "count" in normalized or "how many" in normalized or "number of" in normalized:
        return "count"
    if "highest" in normalized or "max" in normalized or "largest" in normalized or "most" in normalized or "top" in normalized:
        return "max"
    if "lowest" in normalized or "min" in normalized or "smallest" in normalized or "least" in normalized:
        return "min"
    return "sum"


def _detect_top_n(query: str) -> Optional[int]:
    normalized = _normalize_text(query)
    match = re.search(r"top (\d+)", normalized)
    if match:
        return int(match.group(1))
    return None


def _apply_text_filters(df: pd.DataFrame, query: str) -> Tuple[pd.DataFrame, Dict[str, str]]:
    normalized_query = _normalize_text(query)
    filtered = df
    matches: Dict[str, str] = {}
    candidate_phrases = set()

    def add_phrase(phrase: str):
        phrase = phrase.strip()
        phrase = re.sub(r"^(what is|what are|how many|show|list|give me|find|total|average|count|number of)\s+", "", phrase).strip()
        phrase = re.sub(r"\b(are there|is there)$", "", phrase).strip()
        phrase = re.sub(r"\b(invoices?|customers?|vendors?|items?)\b", "", phrase).strip()
        if len(phrase) >= 4:
            candidate_phrases.add(phrase)

    for pattern in [r"\bfor ([a-z0-9 ]+)", r"\bfrom ([a-z0-9 ]+)", r"\bwhere ([a-z0-9 ]+)"]:
        match = re.search(pattern, normalized_query)
        if match:
            phrase = match.group(1).strip()
            add_phrase(phrase)
    for pattern in [r"\b([a-z0-9 ]+?) invoices?\b", r"\b([a-z0-9 ]+?) customers?\b", r"\b([a-z0-9 ]+?) vendors?\b", r"\b([a-z0-9 ]+?) items?\b"]:
        match = re.search(pattern, normalized_query)
        if match:
            add_phrase(match.group(1))

    for column in FILTER_COLUMNS:
        if column not in filtered.columns:
            continue
        series = filtered[column].dropna().astype(str)
        unique_values = sorted({value.strip() for value in series if value.strip()}, key=len, reverse=True)
        for value in unique_values:
            norm_value = _normalize_text(value)
            if len(norm_value) < 4:
                continue
            matched = norm_value in normalized_query
            if not matched:
                for phrase in candidate_phrases:
                    if len(phrase) >= 4 and phrase and phrase in norm_value:
                        matched = True
                        break
            if matched:
                filtered = filtered[filtered[column].astype(str).str.strip().str.lower() == value.lower()]
                matches[column] = value
                break

    return filtered, matches


def _format_number(value: float) -> str:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return "0"
    if abs(value - round(value)) < 1e-9:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}"


def try_answer_invoice_query(question: str, doc_path: str) -> InvoiceQueryResult:
    if not question or question.strip().lower() == "your query":
        return InvoiceQueryResult(False)
    if not os.path.isdir(doc_path):
        return InvoiceQueryResult(False)

    has_structured_files = any(name.lower().endswith((".xlsx", ".csv")) for name in os.listdir(doc_path))
    if not has_structured_files:
        return InvoiceQueryResult(False)

    metric = _detect_metric(question)
    operation = _detect_operation(question)
    group_by = _detect_group_by(question)
    top_n = _detect_top_n(question)

    if metric is None and operation != "count":
        return InvoiceQueryResult(False)

    df = _load_invoice_dataframe(doc_path)
    if df.empty:
        return InvoiceQueryResult(False)

    filtered_df, filters = _apply_text_filters(df, question)
    if filtered_df.empty:
        return InvoiceQueryResult(True, "No matching invoice rows were found.", f"Applied filters: {filters}")

    if operation == "count":
        answer = f"{len(filtered_df):,}"
        details = f"Counted {len(filtered_df):,} invoice rows"
        if filters:
            details += f" after filters {filters}"
        return InvoiceQueryResult(True, answer, details)

    if metric not in filtered_df.columns:
        return InvoiceQueryResult(False)

    metric_series = pd.to_numeric(filtered_df[metric], errors="coerce").dropna()
    if metric_series.empty:
        return InvoiceQueryResult(True, f"No numeric values found for {metric}.")

    if group_by and group_by in filtered_df.columns:
        grouped = (
            filtered_df.assign(__metric=pd.to_numeric(filtered_df[metric], errors="coerce"))
            .dropna(subset=["__metric"])
            .groupby(group_by, dropna=False)["__metric"]
        )

        if operation == "average":
            summary = grouped.mean().sort_values(ascending=False)
        elif operation == "min":
            summary = grouped.sum().sort_values(ascending=True)
        elif operation == "max":
            summary = grouped.sum().sort_values(ascending=False)
        else:
            summary = grouped.sum().sort_values(ascending=False)

        if top_n:
            summary = summary.head(top_n)
            lines = [f"{idx}: {_format_number(val)}" for idx, val in summary.items()]
            return InvoiceQueryResult(
                True,
                "\n".join(lines),
                f"Computed {operation} {metric} grouped by {group_by}" + (f" with filters {filters}" if filters else ""),
            )

        best_key = summary.index[0]
        best_value = summary.iloc[0]
        return InvoiceQueryResult(
            True,
            f"{best_key}: {_format_number(best_value)}",
            f"Computed {operation} {metric} grouped by {group_by}" + (f" with filters {filters}" if filters else ""),
        )

    if operation == "average":
        value = metric_series.mean()
    elif operation == "min":
        value = metric_series.min()
    elif operation == "max":
        value = metric_series.max()
    else:
        value = metric_series.sum()

    answer = _format_number(float(value))
    details = f"Computed {operation} of {metric} over {len(metric_series):,} rows"
    if filters:
        details += f" with filters {filters}"
    return InvoiceQueryResult(True, answer, details)
