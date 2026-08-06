"""Golden retrieval regressions (§5.6).

**One parameterised test walks the whole YAML file.** Adding a regression case
is one entry, not a new test function — so when the operator finds a bad answer
during real use, capturing it permanently takes about a minute.

The corpus here is hand-authored and committed: small enough to reason about,
stable enough to assert on. It is deliberately *not* scraped from the real
corpus, whose contents change as documents are re-exported.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.adapters.postgres import models as db
from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.adapters.postgres.keyword_retriever import PgKeywordRetriever, PgReferenceRetriever
from app.adapters.postgres.repositories import ChunkRepo, SectionRepo
from app.adapters.postgres.vector_retriever import PgVectorRetriever
from app.core.routing import naive_terms
from app.services.query_service import QueryService, SectionLoader
from app.testing.fakes import DeterministicEmbedding, IdentityReranker, ScriptedChat

GOLDEN_FILE = Path(__file__).resolve().parents[1] / "fixtures" / "golden_queries.yaml"

#: The committed golden corpus. Reference numbers use the ORD-YYYY-NN form the
#: spec's examples use, exercising the *other* Philippine convention from the
#: one the real Butuan corpus uses — both are supported and both are tested.
GOLDEN_CORPUS: list[dict[str, Any]] = [
    {
        "ref": "ORD-2024-08",
        "status": "active",
        "doc_type": "ordinance",
        "text": (
            "Section 12. BUSINESS PERMIT FEES. The fee for a new business permit "
            "for a food stall or similar establishment shall be five hundred pesos, "
            "payable on application to the Business Permits and Licensing Office. "
            "The cost covers inspection and the issuance of the mayor's permit."
        ),
    },
    {
        "ref": "ORD-2022-11",
        "status": "superseded",
        "doc_type": "ordinance",
        "text": (
            "Section 9. MARKET STALLS. Vendors occupying public market stalls shall "
            "pay a monthly rental of three hundred pesos to the Office of the City "
            "Economic Enterprises."
        ),
    },
    {
        "ref": "ORD-2024-12",
        "status": "active",
        "doc_type": "ordinance",
        "text": (
            "Seksyon 4. KARAPATAN NG KABATAAN. Ang kabataan ng lungsod ay may "
            "karapatan sa edukasyon, kalusugan, at ligtas na paglilibang. Ang "
            "Sangguniang Kabataan ang mangangasiwa sa mga programang ito."
        ),
    },
    {
        "ref": "ORD-2025-03",
        "status": "active",
        "doc_type": "ordinance",
        "text": (
            "Section 7. EASEMENTS. Barangay Bacsanova shall maintain the drainage "
            "easement along the national highway, clear of obstruction at all times."
        ),
    },
    {
        "ref": "ORD-2019-01",
        "status": "expired",
        "doc_type": "ordinance",
        "text": (
            "Section 2. FEE HOLIDAY. A temporary market stall fee holiday shall "
            "apply to all registered vendors for the duration of this Ordinance."
        ),
    },
]


#: Catalog rows for the service-inquiry cases. Mirrors the document corpus so a
#: mixed query can genuinely need both source classes.
GOLDEN_SERVICES = [
    ("New Business Permit", "Business Permits and Licensing Office", "PHP 1,200.00", None),
    ("Sanitary Permit", "City Health Office", "PHP 350.00", None),
    ("COVID-19 Certificate Reprint", "City Health Office", "Free", date(2023, 12, 31)),
]


def load_cases() -> list[dict[str, Any]]:
    data = yaml.safe_load(GOLDEN_FILE.read_text(encoding="utf-8"))
    return data["queries"]


@pytest.fixture(scope="module")
def embedder() -> DeterministicEmbedding:
    return DeterministicEmbedding(dim=64)


@pytest.fixture
def golden_corpus(db_session, embedder):
    for entry in GOLDEN_CORPUS:
        document = db.Document(
            title=f"Ordinance {entry['ref']}",
            source_filename=f"{entry['ref']}.json",
            content_hash=f"golden-{entry['ref']}",
            mime_type="application/json",
            doc_type=entry["doc_type"],
            status=entry["status"],
            reference_no=entry["ref"],
            metadata_source="pipeline",
            raw_text=entry["text"],
        )
        db_session.add(document)
        db_session.flush()
        section = db.Section(
            document_id=document.id,
            heading="Section",
            heading_path="Section",
            ordinal=0,
            depth=0,
            char_start=0,
            char_end=len(entry["text"]),
            text=entry["text"],
        )
        db_session.add(section)
        db_session.flush()
        db_session.add(
            db.Chunk(
                document_id=document.id,
                section_id=section.id,
                ordinal=0,
                text=entry["text"],
                token_count=len(entry["text"].split()),
                char_start=0,
                char_end=len(entry["text"]),
                embedding=embedder.embed_one(entry["text"]),
                embed_model=embedder.model,
            )
        )

    dataset = db.CatalogDataset(
        name="Golden Charter", source_file="golden.csv", row_count=len(GOLDEN_SERVICES)
    )
    db_session.add(dataset)
    db_session.flush()
    for order, (key, role) in enumerate([("name", "name"), ("office", "office"), ("fee", "fee")]):
        db_session.add(
            db.CatalogField(
                dataset_id=dataset.id,
                source_column=key.title(),
                field_key=key,
                label=key.title(),
                data_type="text",
                semantic_role=role,
                searchable=role != "fee",
                display_order=order,
            )
        )
    for name, office, fee, valid_until in GOLDEN_SERVICES:
        db_session.add(
            db.CatalogRow(
                dataset_id=dataset.id,
                data={"name": name, "office": office, "fee": fee},
                search_text=f"{name} {office}",
                valid_from=date(2021, 1, 1),
                valid_until=valid_until,
                active=valid_until is None,
            )
        )
    db_session.flush()


class GoldenRouter:
    """A deterministic router, so a golden case tests *retrieval*, not the LLM.

    The real router is a small local model whose classification varies; letting
    it decide here would make these regressions flaky for reasons that have
    nothing to do with the retrieval change under test.
    """

    model = "golden-router"

    def __init__(self, case: dict[str, Any]) -> None:
        self.case = case

    def complete(self, system: str, user: str, **kwargs) -> str:
        import json

        return json.dumps(
            {
                "intent": "factual_lookup",
                "doc_types": [],
                "as_of_date": str(self.case["as_of"]),
                "temporal_mode": self.case.get("temporal_mode", "current"),
                "date_range": {"from": None, "to": None},
                "needs_documents": True,
                "needs_catalog": self.case.get("needs_catalog", False),
                "search_terms": naive_terms(self.case["query"]),
                "rewritten_query": self.case["query"],
            }
        )


def build_service(db_session, embedder, case):
    import json

    return QueryService(
        embedding=embedder,
        chat=ScriptedChat([("Sources:", json.dumps({"claims": []}))], model="golden-chat"),
        router_chat=GoldenRouter(case),
        reranker=IdentityReranker(),
        retrievers=[
            PgVectorRetriever(db_session),
            PgKeywordRetriever(db_session),
            PgReferenceRetriever(db_session),
        ],
        catalog_retriever=PgCatalogRetriever(db_session),
        section_loader=SectionLoader(SectionRepo(db_session), ChunkRepo(db_session)),
        lgu_name="City of Butuan",
        config={"vector_top_n": 50, "keyword_top_n": 50, "rerank_top_k": 8},
    )


def fused_refs(result, top_k: int) -> list[str]:
    stage = result.trace.stage("fusion")
    return [c["reference_no"] for c in (stage.output if stage else [])][:top_k]


@pytest.mark.parametrize("case", load_cases(), ids=lambda c: c["id"])
def test_golden_query(case, db_session, golden_corpus, embedder):
    service = build_service(db_session, embedder, case)
    result = service.answer(case["query"], today=case["as_of"])
    top_k = case.get("top_k", 8)
    top = fused_refs(result, top_k)

    for expected in case.get("expect_top_k_contains", []):
        assert expected in top, f"{case['id']}: expected {expected} in the top {top_k}, got {top}"

    for forbidden in case.get("expect_absent", []):
        assert forbidden not in top, f"{case['id']}: {forbidden} must not appear, got {top}"

    expected_retriever = case.get("expect_retriever")
    if expected_retriever:
        stage = result.trace.stage(expected_retriever)
        assert stage is not None and stage.output, (
            f"{case['id']}: {expected_retriever} contributed nothing"
        )

    if case.get("expect_no_answer"):
        assert "could not find" in result.answer or "do not contain" in result.answer

    # -- catalog expectations (§9, GATE 3) ---------------------------------- #
    catalog_names = [
        (s.data or {}).get("name") for s in result.sources if s.source_kind == "catalog"
    ]
    for expected in case.get("expect_catalog_contains", []):
        assert expected in catalog_names, (
            f"{case['id']}: expected service {expected!r}, got {catalog_names}"
        )
    for forbidden in case.get("expect_catalog_absent", []):
        assert forbidden not in catalog_names, (
            f"{case['id']}: {forbidden!r} must not be offered, got {catalog_names}"
        )
    if case.get("expect_both_source_kinds"):
        kinds = {s.source_kind for s in result.sources}
        assert kinds == {"chunk", "catalog"}, f"{case['id']}: got only {kinds}"
    if case.get("expect_no_catalog"):
        assert not catalog_names, f"{case['id']}: catalog ran when not asked"


def test_the_golden_file_is_not_empty():
    """A silently empty file would make every case above vacuously pass."""
    assert len(load_cases()) >= 8


def test_every_case_has_an_id_and_a_query():
    for case in load_cases():
        assert case.get("id") and case.get("query")


def test_case_ids_are_unique():
    ids = [case["id"] for case in load_cases()]
    assert len(ids) == len(set(ids))


def test_every_referenced_ordinance_exists_in_the_golden_corpus():
    """A typo in an expectation would otherwise fail for the wrong reason."""
    known = {entry["ref"] for entry in GOLDEN_CORPUS}
    for case in load_cases():
        for ref in case.get("expect_top_k_contains", []) + case.get("expect_absent", []):
            assert ref in known, f"{case['id']} names {ref}, which is not in the corpus"
