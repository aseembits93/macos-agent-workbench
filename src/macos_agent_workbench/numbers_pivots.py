"""Read-only Numbers IWA inspection for the native pivot feasibility prototype.

This module is verifier-only and intentionally has no document writer. The
numbers-parser writer rewrites pivot refresh metadata, which would destroy the
distinction between a stale submission and a verifier-refreshed copy. Displayed
values (including virtual grand totals) are read independently through Numbers.
"""
from __future__ import annotations

import hashlib
import importlib.metadata
import stat
import zipfile
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID


PARSER_VERSION = "4.23.2"
# Confirmed against actual Numbers 16 inspector labels and saved native files.
AGGREGATIONS = {1: "count_all", 2: "sum"}


class PivotInspectionError(ValueError):
    pass


def container_digest(path: Path) -> str:
    """Bound both supported native containers and hash without rewriting them."""
    def check_zip(file):
        try:
            with zipfile.ZipFile(file) as archive:
                entries = archive.infolist()
                if (len(entries) > 2000 or sum(x.file_size for x in entries) > 256 * 1024 * 1024
                        or "Index/Document.iwa" not in archive.namelist()):
                    raise PivotInspectionError("Invalid or oversized Numbers container")
        except zipfile.BadZipFile as error:
            raise PivotInspectionError("Corrupt Numbers container") from error

    if path.is_symlink():
        raise PivotInspectionError("Numbers container links are prohibited")
    if path.is_file():
        if path.stat().st_size > 64 * 1024 * 1024:
            raise PivotInspectionError("Numbers file exceeds 64 MiB")
        check_zip(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if not path.is_dir():
        raise PivotInspectionError("Expected a Numbers file or package")
    digest, total, count = hashlib.sha256(), 0, 0
    for member in sorted(path.rglob("*")):
        info = member.lstat()
        count += 1
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise PivotInspectionError("Numbers package links or special files prohibited")
        total += info.st_size
        if count > 2000 or total > 64 * 1024 * 1024:
            raise PivotInspectionError("Oversized Numbers package")
        if member.is_file():
            name = member.relative_to(path).as_posix().encode()
            digest.update(len(name).to_bytes(4, "big") + name)
            digest.update(hashlib.sha256(member.read_bytes()).digest())
    if not (path / "Index.zip").is_file():
        raise PivotInspectionError("Native Numbers package is missing Index.zip")
    check_zip(path / "Index.zip")
    return digest.hexdigest()


def _uid(value) -> int:
    return int(value.upper) << 64 | int(value.lower)


def _table_uid(value: str) -> int:
    # TableModelArchive uses the textual CFUUID byte order. PivotOwnerArchive
    # uses a little-endian 128-bit integer. Verified by the source formula's
    # independent CFUUID reference and the UI's source-table link.
    return int.from_bytes(UUID(value).bytes, "little")


def _cached_rows(table) -> list:
    """Keep native cache evidence JSON-compatible across the verifier transport."""
    def value(item):
        if isinstance(item, date):
            return item.isoformat()
        if isinstance(item, timedelta):
            return {"duration_seconds": item.total_seconds()}
        return item
    return [[value(item) for item in row] for row in table.rows(values_only=True)]


def inspect_pivots(path: Path) -> dict:
    """Inspect a bounded saved container without opening or changing it.

    Unknown aggregation/filter/range structures remain raw evidence, never an
    inferred pass. This is not yet a complete task grader or a refresh method.
    """
    if importlib.metadata.version("numbers-parser") != PARSER_VERSION:
        raise PivotInspectionError("Unvalidated Numbers parser version")
    digest = container_digest(path)

    from google.protobuf.json_format import MessageToDict
    from numbers_parser import Document, Table
    from numbers_parser.exceptions import NumbersError
    from numbers_parser.generated import TSTArchives_pb2 as archives

    def proto(message):
        return MessageToDict(message, preserving_proto_field_name=True)

    try:
        document = Document(path)
    except NumbersError as error:
        raise PivotInspectionError("Unreadable native Numbers structure") from error
    model = document._model
    records, native = [], {}
    for sheet in document.sheets:
        for table in sheet.tables:
            tm = model.table_model(table._table_id)
            key = _table_uid(tm.table_id)
            if key in native:
                raise PivotInspectionError("Duplicate native table UUID")
            record = {
                "sheet": sheet.name, "name": table.name, "table_uuid": tm.table_id,
                "native_pivot_flag": bool(model.is_a_pivot_table(table._table_id)),
                "has_pivot_owner": tm.HasField("pivot_owner"),
                "header_rows": table.num_header_rows,
                "cached_values": _cached_rows(table),
            }
            native[key] = (table, tm, record)
            records.append(record)

    for table, tm, record in native.values():
        if not record["native_pivot_flag"]:
            continue
        if not record["has_pivot_owner"]:
            raise PivotInspectionError("Pivot flag without native owner")
        owner = model.get_object(tm.pivot_owner.identifier, archives.PivotOwnerArchive)
        source = native.get(_uid(owner.source_table_uid))
        record["pivot_owner_raw"] = proto(owner)
        record["source_resolved"] = source is not None
        if source is None:
            continue
        source_table, source_tm, source_record = source
        if source_record["native_pivot_flag"]:
            raise PivotInspectionError("Unexpected pivot-as-source structure")
        column_map = model.objects[source_tm.base_column_row_uids.identifier]
        headers = _cached_rows(source_table)[:source_table.num_header_rows]
        columns = {}
        for slot, uid in enumerate(column_map.sorted_column_uids):
            index = column_map.column_index_for_uid[slot]
            columns[_uid(uid)] = {
                "index": index,
                "headers": [row[index] for row in headers],
            }

        def field(rule):
            resolved = columns.get(_uid(rule.column_uid))
            return {"source_column": resolved, "raw": proto(rule)}

        record["source"] = {
            "sheet": source_record["sheet"], "name": source_record["name"],
            "table_uuid": source_record["table_uuid"],
            "reference_formulas": proto(owner.formula_store),
        }
        formulas = record["source"]["reference_formulas"].get("formulas", [])
        nodes = [f.get("formula", {}).get("AST_node_array", {}).get("AST_node", [])
                 for f in formulas]
        # Compared with native whole-table and selected-range creation. A range
        # pivot also carries the whole-table reference, then a second tract.
        record["source"]["coverage"] = (
            "selected_range" if any(n.get("AST_node_type") == "COLON_TRACT_NODE"
                                    for formula in nodes for n in formula)
            else "whole_table" if len(nodes) == 1 and len(nodes[0]) == 2
            and nodes[0][0].get("AST_node_type") == "CELL_REFERENCE_NODE"
            and nodes[0][0].get("AST_row") == {"row": 0, "absolute": True}
            and nodes[0][0].get("AST_column") == {"column": 0, "absolute": True}
            and nodes[0][1].get("AST_function_node_index") == 168
            and nodes[0][1].get("AST_function_node_numArgs") == 1
            else "unknown")
        record["rows"] = [field(x) for x in owner.grouping_columns_for_rows.group_column]
        record["columns"] = [field(x) for x in owner.grouping_columns_for_columns.group_column]
        record["values"] = [field(x) | {"aggregation": AGGREGATIONS.get(x.agg_type),
                                       "show_as_type": x.show_as_type}
                            for x in owner.aggregate_columns.aggregates]
        # Scripting returns hidden cells in display order; IWA cell storage is
        # in base order. Resolve saved hidden UIDs to category/measure labels,
        # then apply those labels to the independent native value extraction.
        lookup = model.objects[tm.base_column_row_uids.identifier]
        row_indexes = {_uid(u): lookup.row_index_for_uid[i]
                       for i, u in enumerate(lookup.sorted_row_uids)}
        col_indexes = {_uid(u): lookup.column_index_for_uid[i]
                       for i, u in enumerate(lookup.sorted_column_uids)}
        record["hidden_rows"], record["hidden_columns"] = [], []
        record["visibility_resolved"] = True
        cached = record["cached_values"]
        categories, label = [], None
        for value in cached[0] if cached else []:
            if value is not None and value != "":
                label = value
            categories.append(label)
        for states in tm.hidden_states_owner.hidden_states:
            for direction, indexes in [("row", row_indexes), ("column", col_indexes)]:
                extent = getattr(states, f"{direction}_hidden_state_extent")
                # A zero-UID filtered summary marker persists after a category
                # vanishes. Native save/reopen still displays both grand totals
                # (retained cutoff fixture/screenshot); it is not a live row.
                if (any(_uid(x.row_or_column_uid) or x.user_hidden or x.pivot_hidden
                        for x in extent.summary_hidden_states)
                        or extent.HasField("summary_pivot_hidden_indexes")):
                    record["visibility_resolved"] = False
                for state in extent.base_hidden_states:
                    if not (state.user_hidden or state.filtered or state.pivot_hidden):
                        continue
                    index = indexes.get(_uid(state.row_or_column_uid))
                    if index is None:
                        # Refresh retains hidden-state tombstones for categories
                        # removed from the live row/column UID lookup.
                        continue
                    elif direction == "row" and index < len(cached):
                        record["hidden_rows"].append(cached[index][0])
                    elif direction == "column" and index < len(categories) and record["values"]:
                        record["hidden_columns"].append({"category": categories[index],
                            "measure_index": (index - 1) % len(record["values"])})
                    else:
                        record["visibility_resolved"] = False
        record["grand_totals"] = {
            "rows": not owner.hide_grand_total_rows,
            "columns": not owner.hide_grand_total_columns,
        }
        record["filter_archives"] = {}

        def filters(value, label):
            if isinstance(value, dict):
                for name, child in value.items():
                    path = f"{label}.{name}"
                    if "filter" in name and isinstance(child, dict) and "identifier" in child:
                        record["filter_archives"][path] = proto(
                            model.objects[int(child["identifier"])])
                    else:
                        filters(child, path)
            elif isinstance(value, list):
                for index, child in enumerate(value):
                    filters(child, f"{label}[{index}]")

        filters(proto(tm), "pivot")
        filters(proto(source_tm), "source")
        info = model.table_info(table._table_id)
        if info.HasField("pivot_data_model"):
            cached_id = info.pivot_data_model.identifier
            cached_tm = model.objects[cached_id]
            cached_table = Table(model, cached_id)
            record["pivot_source_cache"] = {
                "table_uuid": cached_tm.table_id,
                "values": _cached_rows(cached_table),
                "column_uids": proto(model.objects[cached_tm.base_column_row_uids.identifier]),
            }
            # Numbers stores pre-aggregation filters on this internal source
            # snapshot, not directly on the visible pivot's TableModel.
            filters(proto(cached_tm), "pivot_source_cache")

    if container_digest(path) != digest:
        raise PivotInspectionError("Saved container changed during read-only inspection")
    return {"schema_version": 1, "parser_version": PARSER_VERSION,
            "sha256": digest, "tables": records}
