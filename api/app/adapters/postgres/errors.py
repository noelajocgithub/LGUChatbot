"""Telling a bad query apart from a broken database.

Retrievers answer an unparseable query with an empty list (rule 6): a user who
typed `"fee AND"` has asked a bad question, not broken the server. A dropped
connection or a missing extension is the opposite — swallowing it returns "no
results", which reads as "the city has no such ordinance" and is the most
misleading answer the system can give. So only the errors Postgres raises about
the *statement* are caught; everything else propagates and becomes a 500.
"""

from __future__ import annotations

from sqlalchemy.exc import DataError, ProgrammingError

#: Postgres rejected the statement itself — a malformed `to_tsquery` input, a
#: value that will not cast. Retrying cannot help, and the fault is the query's.
BadQueryError = (ProgrammingError, DataError)
