"""A bad query and a broken database must not look the same (§8.2, rule 6).

Contract rule 6 lets a retriever answer an unparseable query with an empty list.
Applied to *every* database error it becomes a lie: a dropped connection then
renders as "the city has no such ordinance". These tests pin the line between
the two. No database is needed — the session is a stub whose ``execute`` raises.
"""

from __future__ import annotations

import pytest
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.adapters.postgres.catalog_retriever import PgCatalogRetriever
from app.adapters.postgres.keyword_retriever import PgKeywordRetriever
from app.ports.retriever import RetrievalQuery

QUERY = RetrievalQuery(text="business permit fee", terms=["permit", "fee"])


class RaisingSession:
    """A session whose every statement fails the way ``exc`` says."""

    def __init__(self, exc: Exception) -> None:
        self.exc = exc
        self.rolled_back = False

    def execute(self, statement):  # noqa: ARG002 - the statement never runs
        raise self.exc

    def rollback(self) -> None:
        self.rolled_back = True


def malformed() -> ProgrammingError:
    """What Postgres raises for `to_tsquery('fee AND')`."""
    return ProgrammingError("SELECT 1", {}, Exception("syntax error in tsquery"))


def outage() -> OperationalError:
    return OperationalError("SELECT 1", {}, Exception("server closed the connection"))


@pytest.mark.parametrize("retriever_class", [PgKeywordRetriever, PgCatalogRetriever])
class TestARejectedStatement:
    def test_it_yields_no_results(self, retriever_class):
        session = RaisingSession(malformed())
        assert retriever_class(session).retrieve(QUERY, 5).candidates == []

    def test_the_failed_transaction_is_cleared(self, retriever_class):
        """Otherwise every later statement on the request fails too."""
        session = RaisingSession(malformed())
        retriever_class(session).retrieve(QUERY, 5)
        assert session.rolled_back


@pytest.mark.parametrize("retriever_class", [PgKeywordRetriever, PgCatalogRetriever])
class TestADatabaseOutage:
    def test_it_propagates(self, retriever_class):
        session = RaisingSession(outage())
        with pytest.raises(OperationalError):
            retriever_class(session).retrieve(QUERY, 5)
