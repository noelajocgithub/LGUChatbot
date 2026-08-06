"""Column → field inference for catalog imports (§9.2). Pure.

**Rules first, LLM second.** The operator's CSVs name the same thing a dozen
ways — "Fee", "Amount", "Bayad", "Halaga", "fee_usd" — and those cases are
predictable, unit-testable and free. The router model is consulted only for
columns the rules cannot resolve, and a column the rules are *unsure* about
returns ``None`` rather than a guess: a wrong mapping produces confidently
wrong service answers, which is the failure mode this whole system exists to
avoid.

Nothing here auto-commits. §9.2 step 3 requires the admin to review the mapping
table first, and this module only ever proposes.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

DataType = Literal["text", "number", "date", "boolean", "money", "list"]
SemanticRole = Literal[
    "name",
    "description",
    "office",
    "fee",
    "processing_time",
    "requirements",
    "eligibility",
    "contact",
    "valid_from",
    "valid_until",
    "reference",
    "code",
    "category",
    "active",
    "none",
]

#: Name patterns per semantic role, most specific first. English, Filipino and
#: the abbreviated forms that appear in real exports.
ROLE_PATTERNS: list[tuple[SemanticRole, tuple[str, ...]]] = [
    (
        "valid_from",
        (
            "valid from",
            "valid_from",
            "start date",
            "start_date",
            "effective date",
            "effective_date",
            "effectivity",
            "petsa ng simula",
            "simula",
            "date from",
            "from date",
        ),
    ),
    (
        "valid_until",
        (
            "valid until",
            "valid_until",
            "valid to",
            "end date",
            "end_date",
            "expiry",
            "expiration",
            "expires",
            "petsa ng katapusan",
            "katapusan",
            "date to",
            "until",
        ),
    ),
    (
        "processing_time",
        (
            "processing time",
            "processing_time",
            "turnaround",
            "turnaround_hours",
            "lead time",
            "duration",
            "tagal ng proseso",
            "tagal",
            "oras ng proseso",
            "working days",
            "processing",
        ),
    ),
    (
        "requirements",
        (
            "requirements",
            "requirement",
            "documentary requirements",
            "documents required",
            "mga kailangan",
            "kailangan",
            "checklist",
            "documents",
        ),
    ),
    (
        "eligibility",
        (
            "eligibility",
            "who may avail",
            "who_may_avail",
            "avail",
            "qualified",
            "sino ang maaari",
            "beneficiar",
        ),
    ),
    (
        "fee",
        (
            "fee",
            "fees",
            "amount",
            "charge",
            "charges",
            "cost",
            "price",
            "rate",
            "bayad",
            "halaga",
            "singil",
            "tuition",
            "payment",
        ),
    ),
    (
        "office",
        (
            "office",
            "responsible office",
            "issuing office",
            "department",
            "issuing department",
            "agency",
            "bureau",
            "division",
            "tanggapan",
            "opisina",
            "unit responsible",
        ),
    ),
    (
        "contact",
        (
            "contact",
            "email",
            "e-mail",
            "telephone",
            "phone",
            "mobile",
            "hotline",
            "contact person",
            "contact number",
        ),
    ),
    (
        "name",
        (
            "service name",
            "service_name",
            "service title",
            "title",
            "permit type",
            "service",
            "transaction",
            "pangalan ng serbisyo",
            "pangalan",
            "name of service",
        ),
    ),
    # "remarks" and "notes" are deliberately absent: in a service catalogue
    # they are annotations, not the service description, and because the first
    # column to claim a single-valued role keeps it, a leading "Remarks" column
    # would steal the role from the real description. Let the model decide.
    (
        "description",
        ("description", "details", "particulars", "summary", "deskripsyon", "paglalarawan"),
    ),
    (
        "reference",
        (
            "legal basis",
            "legal_basis",
            "authority",
            "ordinance",
            "reference",
            "reference_no",
            "citation",
        ),
    ),
    (
        "code",
        ("service code", "service_code", "code", "id", "service_id", "fee_code", "identifier"),
    ),
    ("category", ("category", "classification", "class", "type", "grouping", "uri", "kategorya")),
    ("active", ("active", "is_active", "status", "enabled", "in effect")),
]

#: Currency markers. A column *named* for currency is money regardless of the
#: values it happens to contain.
CURRENCY_MARKERS = ("₱", "php", "peso", "pesos", "usd", "$", "amount", "money")

RE_MONEY_VALUE = re.compile(r"^\s*(?:₱|php|p|usd|\$)\s*[\d,]+(?:\.\d{1,2})?\s*$", re.I)
RE_NUMBER = re.compile(r"^\s*-?[\d,]+(?:\.\d+)?\s*$")
RE_DATE = re.compile(
    r"^\s*(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}/\d{4}|"
    r"[A-Za-z]+\s+\d{1,2},?\s+\d{4}|\d{1,2}\s+[A-Za-z]+\s+\d{4})\s*$"
)
BOOLEAN_VALUES = {
    "true",
    "false",
    "yes",
    "no",
    "y",
    "n",
    "1",
    "0",
    "oo",
    "hindi",
    "active",
    "inactive",
}
#: A value containing several of these is a list, not prose.
LIST_SEPARATORS = (";", "|", "\n")

#: Below this share of agreeing non-empty values, a type is not confident.
TYPE_CONFIDENCE = 0.7

#: For a contested role, the data types that suit it best, strongest first.
ROLE_TYPE_PREFERENCE: dict[SemanticRole, tuple[DataType, ...]] = {
    "fee": ("money", "number", "text"),
    "valid_from": ("date", "text"),
    "valid_until": ("date", "text"),
    "processing_time": ("number", "text", "list"),
    "requirements": ("list", "text"),
    "eligibility": ("list", "text"),
    "active": ("boolean", "text"),
}

#: Every role a column may legitimately hold, derived from the type so the two
#: can never drift. "none" is the absence of a role, not a role.
VALID_ROLES: frozenset[str] = frozenset(get_args(SemanticRole)) - {"none"}

#: Roles only one column may hold.
SINGLE_VALUED_ROLES: set[SemanticRole] = {
    "name",
    "description",
    "fee",
    "office",
    "processing_time",
    "valid_from",
    "valid_until",
    "active",
    "code",
}

#: Data types each role can plausibly hold. A name-based match that contradicts
#: the values is wrong, and wrong here is expensive: `requires_fee` is a boolean
#: flag, not an amount, but its *name* contains "fee". Left unchecked it would
#: claim the fee role and a service card would show "Fee: yes".
ROLE_TYPE_COMPATIBILITY: dict[SemanticRole, set[DataType]] = {
    "fee": {"money", "number", "text"},
    "valid_from": {"date", "text"},
    "valid_until": {"date", "text"},
    "processing_time": {"text", "number", "list"},
    "requirements": {"text", "list"},
    "eligibility": {"text", "list"},
    "name": {"text"},
    "description": {"text", "list"},
    "office": {"text"},
    "contact": {"text"},
    "active": {"boolean", "text"},
}


@dataclass
class FieldProposal:
    """One proposed column mapping, for the admin to review (§9.2 step 3)."""

    source_column: str
    field_key: str
    label: str
    data_type: DataType
    semantic_role: SemanticRole | None
    searchable: bool
    display_order: int
    #: Why this was proposed, shown in the mapping table so an admin can judge
    #: it without reading the code.
    rationale: str = ""
    #: True when the rules abstained and the LLM should be asked (§9.2 step 2).
    needs_llm: bool = False
    samples: list[str] = field(default_factory=list)


def normalize_header(header: str) -> str:
    """Fold accents, lowercase, collapse punctuation to spaces."""
    folded = unicodedata.normalize("NFKD", header)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return re.sub(r"[\s_\-/]+", " ", folded.lower()).strip()


def to_field_key(header: str) -> str:
    """A stable snake_case key. Never empty, never starts with a digit."""
    key = re.sub(r"[^a-z0-9]+", "_", normalize_header(header)).strip("_")
    if not key:
        key = "field"
    if key[0].isdigit():
        key = f"f_{key}"
    return key


def infer_role(header: str) -> tuple[SemanticRole | None, str]:
    """Match a column name to a semantic role. ``None`` means defer to the LLM.

    Longer patterns are preferred so "processing time" beats "time", and
    "valid until" beats "valid".
    """
    normalized = normalize_header(header)
    best: tuple[int, SemanticRole, str] | None = None

    for role, patterns in ROLE_PATTERNS:
        for pattern in patterns:
            if pattern == normalized:
                return role, f"column name is exactly {pattern!r}"
            if pattern in normalized:
                score = len(pattern)
                if best is None or score > best[0]:
                    best = (score, role, pattern)

    if best is None:
        return None, "no rule matched; defer to the model"
    return best[1], f"column name contains {best[2]!r}"


def _classify_value(value: str) -> DataType | None:
    text = value.strip()
    if not text:
        return None
    if RE_MONEY_VALUE.match(text):
        return "money"
    if RE_DATE.match(text):
        return "date"
    if text.lower() in BOOLEAN_VALUES:
        return "boolean"
    if RE_NUMBER.match(text):
        return "number"
    if any(sep in text for sep in LIST_SEPARATORS) and len(text) > 20:
        return "list"
    return "text"


def infer_type(header: str, samples: list[str]) -> tuple[DataType, str]:
    """Sniff a column's type from its values, with the name as a tiebreaker."""
    values = [s for s in samples if s and s.strip()]
    if not values:
        return "text", "no sample values; defaulted to text"

    counts: dict[DataType, int] = {}
    for value in values:
        classified = _classify_value(value)
        if classified:
            counts[classified] = counts.get(classified, 0) + 1

    if not counts:
        return "text", "no classifiable values"

    winner, hits = max(counts.items(), key=lambda kv: kv[1])
    share = hits / len(values)
    normalized = normalize_header(header)

    # A column named for currency holds money even when the values are bare
    # numbers — "amount_php" with values "45.00" is not a plain number.
    if winner == "number" and any(marker in normalized for marker in CURRENCY_MARKERS):
        return "money", "values are numeric and the column name indicates currency"

    if share < TYPE_CONFIDENCE:
        return "text", (f"values disagree ({winner} only {share:.0%}); defaulted to text")
    return winner, f"{share:.0%} of values look like {winner}"


def is_searchable(role: SemanticRole | None, data_type: DataType) -> bool:
    """Which fields belong in ``search_text``.

    Dates, booleans and bare numbers add noise to a text index without ever
    being what a citizen types.
    """
    if data_type in ("date", "boolean", "number"):
        return False
    return role not in ("valid_from", "valid_until", "active")


def propose_field(header: str, samples: list[str], display_order: int) -> FieldProposal:
    """Propose one column mapping. Never raises, never guesses silently."""
    role, role_why = infer_role(header)
    data_type, type_why = infer_type(header, samples)

    # A money-typed column is a fee even when its name did not say so.
    if role is None and data_type == "money":
        role, role_why = "fee", "values look like money"

    # The values overrule the name. A name-based match the data contradicts is
    # a mis-mapping, and §9.2 is explicit that those produce confidently wrong
    # service answers.
    allowed = ROLE_TYPE_COMPATIBILITY.get(role) if role else None
    if allowed is not None and data_type not in allowed:
        role_why = (
            f"name suggested {role!r}, but the values are {data_type}; left unmapped for review"
        )
        role = None

    return FieldProposal(
        source_column=header,
        field_key=to_field_key(header),
        label=header.strip() or to_field_key(header),
        data_type=data_type,
        semantic_role=role,
        searchable=is_searchable(role, data_type),
        display_order=display_order,
        rationale=f"{role_why}; {type_why}",
        needs_llm=role is None,
        samples=[s for s in samples[:3] if s],
    )


def propose_mapping(
    headers: list[str], rows: list[list[str]], *, sample_size: int = 20
) -> list[FieldProposal]:
    """Propose a mapping for every column, from the header and 20 sample rows."""
    proposals: list[FieldProposal] = []
    seen_keys: set[str] = set()

    for index, header in enumerate(headers):
        samples = [str(row[index]) for row in rows[:sample_size] if index < len(row)]
        proposal = propose_field(header, samples, index)

        # Field keys must be unique within a dataset: two columns called "Fee"
        # would otherwise silently collapse into one.
        key = proposal.field_key
        suffix = 2
        while key in seen_keys:
            key = f"{proposal.field_key}_{suffix}"
            suffix += 1
        proposal.field_key = key
        seen_keys.add(key)
        proposals.append(proposal)

    _resolve_duplicate_roles(proposals)
    return proposals


def _resolve_duplicate_roles(proposals: list[FieldProposal]) -> None:
    """Keep one column per single-valued role; demote the rest.

    "Fee", "Bayad na Dagdag" and "amount_php" can all look like the fee column.
    The winner is chosen by **how well its data type suits the role**, not by
    position — position would hand the fee role to `fee_name` ("Mayor's permit
    fee") purely because it appears before `amount_php`, and a service card
    would then show the fee's *name* where its amount belongs.

    Demoted columns keep their type and lose only the role, so nothing is lost
    and an admin can promote a different one.
    """
    for role in SINGLE_VALUED_ROLES:
        contenders = [p for p in proposals if p.semantic_role == role]
        if len(contenders) < 2:
            continue

        preference = ROLE_TYPE_PREFERENCE.get(role, ())

        def rank(proposal: FieldProposal, preference: tuple = preference) -> tuple[int, int]:
            try:
                type_rank = preference.index(proposal.data_type)
            except ValueError:
                type_rank = len(preference)
            return (type_rank, proposal.display_order)

        winner = min(contenders, key=rank)
        for proposal in contenders:
            if proposal is winner:
                continue
            proposal.rationale += (
                f"; '{role}' went to {winner.source_column!r} ({winner.data_type} suits it better)"
            )
            proposal.semantic_role = None
            proposal.needs_llm = True


def duplicate_single_valued_roles(proposals: list[FieldProposal]) -> dict[str, list[str]]:
    """Roles held by more than one column, as ``{role: [column, ...]}``.

    Shared by the import guard and the admin screen so both describe the same
    condition in the same words.
    """
    held: dict[str, list[str]] = {}
    for proposal in proposals:
        if proposal.semantic_role in SINGLE_VALUED_ROLES:
            held.setdefault(proposal.semantic_role, []).append(proposal.source_column)
    return {role: columns for role, columns in held.items() if len(columns) > 1}


def vet_proposed_role(
    proposal: FieldProposal, role: str, proposals: list[FieldProposal]
) -> str | None:
    """Judge a role the *model* proposed. Returns a rejection reason, or None.

    The rules pass already applies both of these checks, but it applies them
    before the model is consulted — so a model answer went straight onto the
    proposal unexamined. Observed on the real Citizen's Charter: the rules
    correctly declined ``requires_fee`` (a boolean cannot be a fee), the model
    was asked, and it answered ``processing_time`` — a role another column
    already held and a type it cannot hold. The import stored both, and a
    service card would have shown "Processing time: false".

    A model guess deserves the same scrutiny as a name match, not less.
    """
    if role not in VALID_ROLES:
        return f"model proposed unknown role {role!r}"

    allowed = ROLE_TYPE_COMPATIBILITY.get(role)  # type: ignore[arg-type]
    if allowed is not None and proposal.data_type not in allowed:
        return f"model proposed {role!r}, but the values are {proposal.data_type}"

    if role in SINGLE_VALUED_ROLES:
        holder = next(
            (p for p in proposals if p is not proposal and p.semantic_role == role),
            None,
        )
        if holder is not None:
            return f"model proposed {role!r}, but {holder.source_column!r} already holds it"

    return None


def build_search_text(row: dict[str, Any], fields: list[FieldProposal]) -> str:
    """Concatenate the searchable fields into the text a citizen query matches."""
    parts: list[str] = []
    for proposal in sorted(fields, key=lambda f: f.display_order):
        if not proposal.searchable:
            continue
        value = row.get(proposal.field_key)
        if value is None or str(value).strip() == "":
            continue
        parts.append(str(value).strip())
    return " ".join(parts)


LLM_MAPPING_SCHEMA = {
    "type": "object",
    "properties": {
        "semantic_role": {
            "type": "string",
            "enum": [
                "name",
                "description",
                "office",
                "fee",
                "processing_time",
                "requirements",
                "eligibility",
                "contact",
                "valid_from",
                "valid_until",
                "reference",
                "code",
                "category",
                "active",
                "none",
            ],
        }
    },
    "required": ["semantic_role"],
}

LLM_MAPPING_PROMPT = """You classify a column from a local government service \
catalogue.

Column name: {header}
Example values: {samples}

Reply with JSON only, choosing the single best semantic_role. Use "none" if the \
column does not correspond to any of them."""
