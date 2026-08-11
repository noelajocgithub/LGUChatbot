"""Catalog import (§9.2). Rules first, LLM second, admin last.

The flow is deliberately two-phase:

1. ``propose`` parses the file, samples rows, and returns a mapping for the
   admin to review. **Nothing is written.**
2. ``commit`` takes the (possibly edited) mapping and imports the rows.

§9.2 step 3 is emphatic that this is the highest-risk screen in Phase 3 — a bad
mapping produces confidently wrong service answers — so there is no path that
imports without a mapping having been returned to a human first.
"""

from __future__ import annotations

import csv
import io
import logging
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.adapters.postgres import models as db
from app.core.catalog_mapping import (
    LLM_MAPPING_PROMPT,
    LLM_MAPPING_SCHEMA,
    FieldProposal,
    build_search_text,
    duplicate_single_valued_roles,
    propose_mapping,
    vet_proposed_role,
)
from app.core.llm_output import extract_json
from app.core.temporal import parse_date
from app.ports.services import ChatPort

logger = logging.getLogger("lgu_kb.catalog")

SAMPLE_ROWS = 20
PREVIEW_ROWS = 10


@dataclass
class MappingProposal:
    """What the admin reviews before anything is written."""

    name: str
    source_file: str
    fields: list[FieldProposal]
    preview: list[dict[str, Any]] = field(default_factory=list)
    total_rows: int = 0
    notes: list[str] = field(default_factory=list)


@dataclass
class ImportResult:
    dataset_id: int
    name: str
    rows_imported: int
    rows_inactive: int
    deactivated_datasets: list[int] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def read_tabular(data: bytes, filename: str) -> tuple[list[str], list[list[str]]]:
    """Read a CSV or XLSX into ``(headers, rows)``. Reuses the §7.1 sniffing."""
    suffix = Path(filename).suffix.lower()

    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        sheet = workbook.worksheets[0]
        rows = [
            ["" if cell is None else str(cell) for cell in row]
            for row in sheet.iter_rows(values_only=True)
        ]
        workbook.close()
        rows = [r for r in rows if any(c.strip() for c in r)]
        return (rows[0], rows[1:]) if rows else ([], [])

    # CSV: the BOM must be detected explicitly, not by decode order (§7.1).
    if data.startswith(b"\xef\xbb\xbf"):
        text = data.decode("utf-8-sig")
    else:
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1", errors="replace")

    try:
        dialect = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    return (rows[0], rows[1:]) if rows else ([], [])


class CatalogService:
    def __init__(self, session, *, chat: ChatPort | None = None) -> None:
        self.session = session
        #: Consulted only for columns the rules could not resolve (§9.2 step 2).
        self.chat = chat

    # -- phase 1: propose ---------------------------------------------------- #

    def propose(self, data: bytes, *, filename: str, name: str | None = None) -> MappingProposal:
        """Parse, infer a mapping, and build a preview. Writes nothing."""
        headers, rows = read_tabular(data, filename)
        notes: list[str] = []
        if not headers:
            return MappingProposal(
                name=name or Path(filename).stem,
                source_file=filename,
                fields=[],
                notes=["the file has no readable header row"],
            )

        fields = propose_mapping(headers, rows, sample_size=SAMPLE_ROWS)
        resolved = self._ask_llm_for_unresolved(fields, notes=notes)
        if resolved:
            notes.append(f"the model resolved {resolved} column(s) the rules could not")

        unresolved = [f.source_column for f in fields if f.semantic_role is None]
        if unresolved:
            notes.append(f"still unmapped, and safe to leave as 'none': {', '.join(unresolved)}")

        return MappingProposal(
            name=name or Path(filename).stem,
            source_file=filename,
            fields=fields,
            preview=[self._row_dict(row, fields) for row in rows[:PREVIEW_ROWS]],
            total_rows=len(rows),
            notes=notes,
        )

    def _ask_llm_for_unresolved(self, fields: list[FieldProposal], *, notes: list[str]) -> int:
        """§9.2 step 2: rules first, the model only for what they could not resolve.

        A model that cannot be reached leaves columns unmapped, which looks
        exactly like a model that answered "none" — so the failure is reported
        in the proposal notes the admin reads, not only in the log.
        """
        if self.chat is None:
            return 0
        resolved = 0
        failures: list[str] = []
        for proposal in fields:
            if not proposal.needs_llm:
                continue
            try:
                reply = self.chat.complete(
                    "You classify columns from a local government service catalogue.",
                    LLM_MAPPING_PROMPT.format(
                        header=proposal.source_column,
                        samples=", ".join(proposal.samples) or "(none)",
                    ),
                    json_schema=LLM_MAPPING_SCHEMA,
                )
                payload = extract_json(reply)
            except Exception as exc:
                logger.warning("mapping model failed for %s: %s", proposal.source_column, exc)
                failures.append(f"{proposal.source_column} ({type(exc).__name__}: {exc})")
                continue

            role = (payload or {}).get("semantic_role") if isinstance(payload, dict) else None
            if not isinstance(role, str) or role == "none":
                continue

            # The model's answer gets the same scrutiny as a name match. It is
            # a weaker signal than the rules, not a stronger one.
            rejection = vet_proposed_role(proposal, role, fields)
            if rejection:
                logger.info("rejected model role for %s: %s", proposal.source_column, rejection)
                proposal.rationale += f"; {rejection}; left unmapped for review"
                continue

            proposal.semantic_role = role  # type: ignore[assignment]
            proposal.rationale += f"; model proposed {role!r}"
            proposal.needs_llm = False
            resolved += 1

        if failures:
            notes.append(
                f"the mapping model could not be consulted for {len(failures)} column(s): "
                + "; ".join(failures)
            )
        return resolved

    # -- phase 2: commit ----------------------------------------------------- #

    def commit(
        self,
        data: bytes,
        *,
        filename: str,
        name: str,
        fields: list[FieldProposal],
        today: date,
        replace_existing: bool = True,
    ) -> ImportResult:
        """Import rows under an admin-approved mapping."""
        headers, rows = read_tabular(data, filename)
        if not headers:
            raise ValueError(f"{filename}: no readable header row")

        # The review screen blocks this, but the screen is not the boundary —
        # this method is, and it is reachable directly. Two columns holding one
        # single-valued role means a service card renders one of them and
        # silently drops the other, with nothing downstream able to notice.
        for role, holders in duplicate_single_valued_roles(fields).items():
            raise ValueError(
                f"{' and '.join(holders)} both claim the '{role}' role; only one column may hold it"
            )

        notes: list[str] = []
        deactivated: list[int] = []
        if replace_existing:
            # §9.2/GATE 3 item 6: re-importing a corrected file deactivates the
            # old dataset rather than deleting it, so the change is reversible
            # and the old rows remain auditable.
            for existing in self.session.scalars(
                select(db.CatalogDataset).where(
                    db.CatalogDataset.name == name, db.CatalogDataset.active.is_(True)
                )
            ):
                existing.active = False
                deactivated.append(existing.id)

        dataset = db.CatalogDataset(name=name, source_file=filename, row_count=0)
        self.session.add(dataset)
        self.session.flush()

        for proposal in fields:
            self.session.add(
                db.CatalogField(
                    dataset_id=dataset.id,
                    source_column=proposal.source_column,
                    field_key=proposal.field_key,
                    label=proposal.label,
                    data_type=proposal.data_type,
                    semantic_role=proposal.semantic_role,
                    searchable=proposal.searchable,
                    display_order=proposal.display_order,
                )
            )

        by_role = {f.semantic_role: f.field_key for f in fields if f.semantic_role}
        inactive = 0
        for row in rows:
            record = self._row_dict(row, fields)
            valid_from = self._date_of(record, by_role.get("valid_from"), today)
            valid_until = self._date_of(record, by_role.get("valid_until"), today)
            # §9.2 step 5: a row past its validity window is inactive on import.
            active = not (valid_until is not None and valid_until < today)
            if not active:
                inactive += 1
            self.session.add(
                db.CatalogRow(
                    dataset_id=dataset.id,
                    data=record,
                    search_text=build_search_text(record, fields),
                    valid_from=valid_from,
                    valid_until=valid_until,
                    active=active,
                )
            )

        dataset.row_count = len(rows)
        self.session.flush()

        if inactive:
            notes.append(
                f"{inactive} row(s) are past their validity window and were imported inactive"
            )
        if deactivated:
            notes.append(f"deactivated {len(deactivated)} earlier version(s) of this dataset")

        return ImportResult(
            dataset_id=dataset.id,
            name=name,
            rows_imported=len(rows),
            rows_inactive=inactive,
            deactivated_datasets=deactivated,
            notes=notes,
        )

    # -- helpers -------------------------------------------------------------- #

    def _row_dict(self, row: list[str], fields: list[FieldProposal]) -> dict[str, Any]:
        return {
            proposal.field_key: (
                row[proposal.display_order].strip() if proposal.display_order < len(row) else ""
            )
            for proposal in fields
        }

    def _date_of(self, record: dict[str, Any], key: str | None, today: date) -> date | None:
        if not key:
            return None
        return parse_date(str(record.get(key) or ""), today=today)


class CatalogRepo:
    """Reads for the admin surface. Thin."""

    def __init__(self, session) -> None:
        self.session = session

    def datasets(self, *, include_inactive: bool = True) -> list[db.CatalogDataset]:
        statement = select(db.CatalogDataset).order_by(
            db.CatalogDataset.imported_at.desc(), db.CatalogDataset.id.desc()
        )
        if not include_inactive:
            statement = statement.where(db.CatalogDataset.active.is_(True))
        return list(self.session.scalars(statement))

    def fields_for(self, dataset_id: int) -> list[db.CatalogField]:
        return list(
            self.session.scalars(
                select(db.CatalogField)
                .where(db.CatalogField.dataset_id == dataset_id)
                .order_by(db.CatalogField.display_order)
            )
        )

    def sample_rows(self, dataset_id: int, limit: int = 10) -> list[db.CatalogRow]:
        return list(
            self.session.scalars(
                select(db.CatalogRow)
                .where(db.CatalogRow.dataset_id == dataset_id)
                .order_by(db.CatalogRow.id)
                .limit(limit)
            )
        )

    def set_active(self, dataset_id: int, active: bool) -> None:
        dataset = self.session.get(db.CatalogDataset, dataset_id)
        if dataset is not None:
            dataset.active = active

    def delete(self, dataset_id: int) -> None:
        dataset = self.session.get(db.CatalogDataset, dataset_id)
        if dataset is not None:
            self.session.delete(dataset)
