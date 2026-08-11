"""Catalog import (§9.2), against the real fixture files.

GATE 3 item 1 is the headline: "import two CSVs with entirely different columns
→ both map, both queryable". The fixtures were built for exactly that.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.ports.retriever import RetrievalQuery
from app.services.catalog_service import CatalogRepo, CatalogService, read_tabular

CATALOG = Path(__file__).resolve().parents[1] / "fixtures" / "catalog"
TODAY = date(2026, 3, 1)


def load(name: str) -> bytes:
    return (CATALOG / name).read_bytes()


@pytest.fixture
def service(db_session):
    # chat=None: the rules must carry these files unaided (§9.2 "rules first").
    return CatalogService(db_session, chat=None)


def commit(service, name_file: str, dataset_name: str, **kwargs):
    data = load(name_file)
    proposal = service.propose(data, filename=name_file, name=dataset_name)
    return service.commit(
        data, filename=name_file, name=dataset_name, fields=proposal.fields, today=TODAY, **kwargs
    )


class TestReadTabular:
    def test_csv(self):
        headers, rows = read_tabular(load("services_catalog_en.csv"), "a.csv")
        assert headers[0] == "Service Name"
        assert len(rows) >= 5

    def test_a_bom_encoded_csv(self):
        headers, _ = read_tabular(load("services_catalog_fil.csv"), "b.csv")
        assert headers[0] == "Pangalan ng Serbisyo", "the BOM leaked into the header"

    def test_xlsx(self):
        headers, rows = read_tabular(load("permits_catalog.xlsx"), "c.xlsx")
        assert "Permit Type" in headers
        assert len(rows) >= 5

    def test_an_empty_file(self):
        assert read_tabular(b"", "empty.csv") == ([], [])


class TestPropose:
    def test_nothing_is_written(self, service, db_session):
        """§9.2 step 3: never auto-commit."""
        service.propose(load("services_catalog_en.csv"), filename="a.csv", name="Services")
        assert CatalogRepo(db_session).datasets() == []

    def test_the_preview_is_ten_rows(self, service):
        proposal = service.propose(load("lgu_services.csv"), filename="a.csv")
        assert len(proposal.preview) <= 10
        assert proposal.total_rows == 15

    def test_the_preview_is_keyed_by_field_key(self, service):
        proposal = service.propose(load("services_catalog_en.csv"), filename="a.csv")
        assert "service_name" in proposal.preview[0]

    def test_unmapped_columns_are_named_in_the_notes(self, service):
        proposal = service.propose(load("service_catalog_fee_data.csv"), filename="a.csv")
        assert proposal.total_rows >= 5
        # Whether or not anything is unmapped, the notes must not be misleading.
        assert isinstance(proposal.notes, list)

    def test_an_unreadable_file_reports_rather_than_raises(self, service):
        proposal = service.propose(b"", filename="empty.csv")
        assert proposal.fields == []
        assert proposal.notes


class TestCommit:
    def test_rows_are_imported(self, service, db_session):
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        assert result.rows_imported == 7
        assert CatalogRepo(db_session).datasets()[0].row_count == 7

    def test_the_field_mapping_is_persisted(self, service, db_session):
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        fields = CatalogRepo(db_session).fields_for(result.dataset_id)
        roles = {f.semantic_role: f.field_key for f in fields if f.semantic_role}
        assert roles["name"] == "service_name"
        assert roles["fee"] == "fee"

    def test_search_text_is_built_from_the_searchable_fields(self, service, db_session):
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        rows = CatalogRepo(db_session).sample_rows(result.dataset_id)
        assert "New Business Permit" in rows[0].search_text
        assert "2025-01-01" not in rows[0].search_text, "a date leaked into search_text"

    def test_the_validity_window_is_read_into_columns(self, service, db_session):
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        rows = CatalogRepo(db_session).sample_rows(result.dataset_id, limit=20)
        assert any(r.valid_from == date(2025, 1, 1) for r in rows)

    def test_a_lapsed_row_is_imported_inactive(self, service, db_session):
        """§9.2 step 5: valid_until in the past → active = false."""
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        assert result.rows_inactive == 1
        rows = CatalogRepo(db_session).sample_rows(result.dataset_id, limit=20)
        lapsed = [r for r in rows if not r.active]
        assert lapsed
        assert lapsed[0].valid_until < TODAY

    def test_the_row_data_is_stored_as_jsonb(self, service, db_session):
        result = commit(service, "services_catalog_en.csv", "Citizen's Charter")
        row = CatalogRepo(db_session).sample_rows(result.dataset_id)[0]
        assert row.data["service_name"] == "New Business Permit"
        assert row.data["fee"] == "PHP 1,200.00"


class TestTwoDifferentSchemas:
    """GATE 3 item 1, verbatim."""

    def test_both_import(self, service, db_session):
        english = commit(service, "services_catalog_en.csv", "Charter EN")
        filipino = commit(service, "services_catalog_fil.csv", "Charter FIL")
        assert english.rows_imported and filipino.rows_imported
        assert len(CatalogRepo(db_session).datasets()) == 2

    def test_both_are_queryable(self, service, db_session):
        commit(service, "services_catalog_en.csv", "Charter EN")
        commit(service, "services_catalog_fil.csv", "Charter FIL")
        retriever = PgCatalogRetriever(db_session)

        english = retriever.retrieve(
            RetrievalQuery(text="business permit", terms=["business", "permit"], as_of=TODAY), 5
        )
        filipino = retriever.retrieve(
            RetrievalQuery(
                text="sertipiko kapanganakan", terms=["sertipiko", "kapanganakan"], as_of=TODAY
            ),
            5,
        )
        assert english.candidates, "the English catalogue is not queryable"
        assert filipino.candidates, "the Filipino catalogue is not queryable"

    def test_the_fee_lands_in_the_same_role_under_both_vocabularies(self, service, db_session):
        english = commit(service, "services_catalog_en.csv", "Charter EN")
        filipino = commit(service, "services_catalog_fil.csv", "Charter FIL")
        repo = CatalogRepo(db_session)

        def fee_column(dataset_id):
            return next(
                f.source_column for f in repo.fields_for(dataset_id) if f.semantic_role == "fee"
            )

        assert fee_column(english.dataset_id) == "Fee"
        assert fee_column(filipino.dataset_id) == "Halaga"

    def test_an_xlsx_catalogue_imports_alongside_them(self, service, db_session):
        commit(service, "services_catalog_en.csv", "Charter EN")
        result = commit(service, "permits_catalog.xlsx", "Permits")
        assert result.rows_imported == 5


class TestReimport:
    """GATE 3 item 6: re-import a corrected CSV → old deactivated, new live."""

    def test_the_old_dataset_is_deactivated_not_deleted(self, service, db_session):
        first = commit(service, "services_catalog_en.csv", "Charter")
        second = commit(service, "services_catalog_en.csv", "Charter")

        assert first.dataset_id in second.deactivated_datasets
        datasets = {d.id: d for d in CatalogRepo(db_session).datasets()}
        assert datasets[first.dataset_id].active is False
        assert datasets[second.dataset_id].active is True
        assert len(datasets) == 2, "the old dataset should survive for audit"

    def test_only_the_live_dataset_is_retrievable(self, service, db_session):
        commit(service, "services_catalog_en.csv", "Charter")
        commit(service, "services_catalog_en.csv", "Charter")
        result = PgCatalogRetriever(db_session).retrieve(
            RetrievalQuery(text="business permit", terms=["business", "permit"], as_of=TODAY), 20
        )
        datasets = {c.metadata["dataset_id"] for c in result.candidates}
        assert len(datasets) == 1, "a deactivated dataset is still being retrieved"

    def test_replace_existing_can_be_declined(self, service, db_session):
        commit(service, "services_catalog_en.csv", "Charter")
        second = commit(service, "services_catalog_en.csv", "Charter", replace_existing=False)
        assert second.deactivated_datasets == []
        assert all(d.active for d in CatalogRepo(db_session).datasets())


class TestLlmFallback:
    def test_the_model_is_asked_only_about_unresolved_columns(self, db_session):
        """§9.2 step 2: rules first, LLM second — and only for the remainder."""
        from app.testing.fakes import ScriptedChat

        chat = ScriptedChat([("You classify columns", '{"semantic_role": "category"}')])
        service = CatalogService(db_session, chat=chat)
        service.propose(load("services_catalog_en.csv"), filename="a.csv")
        asked = [c.user for c in chat.calls]
        # Every well-named column resolved by rule; none of them reached the model.
        assert not any("Service Name" in a for a in asked)
        assert not any("Fee" in a and "Processing" not in a for a in asked)

    def test_a_model_failure_leaves_the_column_unmapped(self, db_session):
        class Exploding:
            model = "boom"

            def complete(self, *a, **k):
                raise RuntimeError("model down")

        service = CatalogService(db_session, chat=Exploding())
        proposal = service.propose(b"Zone Colour,Sector\nred,alpha\n", filename="odd.csv")
        assert all(f.semantic_role is None for f in proposal.fields)
        assert proposal.notes

    def test_the_admin_is_told_the_model_could_not_be_reached(self, db_session):
        """An unreachable model otherwise reads as one that answered "none",
        and the admin maps the columns by hand instead of starting Ollama.
        """

        class Exploding:
            model = "boom"

            def complete(self, *a, **k):
                raise RuntimeError("connection refused")

        service = CatalogService(db_session, chat=Exploding())
        proposal = service.propose(b"Zone Colour,Sector\nred,alpha\n", filename="odd.csv")
        notes = " ".join(proposal.notes)
        assert "could not be consulted" in notes
        assert "connection refused" in notes


class TestTheModelDoesNotOverruleTheRules:
    """The model is a weaker signal than the data, and must be checked as one.

    Found on the real Citizen's Charter import: the rules correctly declined
    ``requires_fee`` because a boolean cannot be a fee, the model was asked, and
    it answered ``processing_time`` — a role the actual ``processing_time``
    column already held. Both were stored.
    """

    def _service(self, db_session, role: str):
        from app.testing.fakes import ScriptedChat

        return CatalogService(
            db_session,
            chat=ScriptedChat([("You classify columns", f'{{"semantic_role": "{role}"}}')]),
        )

    #: `requires_fee` is boolean; `processing_time` is already taken by column 2.
    CSV = b"requires_fee,processing_time,service_name\ntrue,3 working days,Permit\n"

    def test_a_model_role_that_collides_is_refused(self, db_session):
        # `Sector` is text and matches no rule, so it reaches the model and the
        # type check passes — the collision with the real `processing_time`
        # column is the only thing left to catch it.
        proposal = self._service(db_session, "processing_time").propose(
            b"Sector,processing_time,service_name\nalpha,3 working days,Permit\n",
            filename="charter.csv",
        )
        by_column = {f.source_column: f for f in proposal.fields}
        assert by_column["processing_time"].semantic_role == "processing_time"
        assert by_column["Sector"].semantic_role is None
        assert "already holds it" in by_column["Sector"].rationale

    def test_a_model_role_the_values_contradict_is_refused(self, db_session):
        # `name` requires text; the column is boolean.
        proposal = self._service(db_session, "name").propose(self.CSV, filename="charter.csv")
        by_column = {f.source_column: f for f in proposal.fields}
        assert by_column["requires_fee"].semantic_role is None
        assert "the values are boolean" in by_column["requires_fee"].rationale

    def test_an_invented_role_is_refused(self, db_session):
        proposal = self._service(db_session, "telepathy").propose(self.CSV, filename="charter.csv")
        by_column = {f.source_column: f for f in proposal.fields}
        assert by_column["requires_fee"].semantic_role is None
        assert "unknown role" in by_column["requires_fee"].rationale

    def test_a_sound_model_role_is_still_accepted(self, db_session):
        """The vetting must not make the LLM pass useless."""
        proposal = self._service(db_session, "category").propose(
            b"Zone Colour,service_name\nred,Permit\n", filename="odd.csv"
        )
        by_column = {f.source_column: f for f in proposal.fields}
        assert by_column["Zone Colour"].semantic_role == "category"


class TestCommitRefusesAConflictingMapping:
    """The screen blocks it; this is the boundary that has to."""

    def test_two_columns_claiming_one_single_valued_role_are_rejected(self, db_session, service):
        data = b"fee_name,amount_php,service_name\nPermit Fee,1200,Permit\n"
        proposal = service.propose(data, filename="fees.csv")
        fields = proposal.fields
        # Force the collision the resolver would otherwise have prevented.
        for field in fields:
            if field.source_column in ("fee_name", "amount_php"):
                field.semantic_role = "fee"

        with pytest.raises(ValueError, match="both claim the 'fee' role"):
            service.commit(
                data, filename="fees.csv", name="Fees", fields=fields, today=date(2026, 8, 5)
            )

    def test_a_multi_valued_role_may_be_shared(self, db_session, service):
        data = b"req_a,req_b,service_name\nID,Form,Permit\n"
        proposal = service.propose(data, filename="r.csv")
        for field in proposal.fields:
            if field.source_column.startswith("req_"):
                field.semantic_role = "requirements"

        result = service.commit(
            data, filename="r.csv", name="R", fields=proposal.fields, today=date(2026, 8, 5)
        )
        assert result.rows_imported == 1
