#!/usr/bin/env python3
"""Generate the synthetic CSV/XLSX fixtures.

Deterministic by construction — no randomness, no clock. Re-running produces
byte-identical files, so the fixtures can be committed and a diff means someone
changed the data on purpose.

Two fixture families, with different jobs:

``tests/fixtures/corpus/``
    GATE 1 item 2: "upload one file of each format not represented [in the
    corpus] so every parser is exercised". These go through the **prose** path
    (§7.1) — CSV rendered as a Markdown table, XLSX one logical document per
    sheet — and must therefore contain readable, answerable content.

``tests/fixtures/catalog/``
    Phase 3 (§9.2). These go through the **structured** path and deliberately
    disagree with each other about column naming, because the operator's real
    CSVs do: "Fee", "Amount", "Bayad" and "Halaga" all mean the same thing, and
    ``core/catalog_mapping.py`` has to resolve that with rules before falling
    back to the LLM.

Every row is invented. Ordinance numbers reuse real series from the corpus so
cross-referencing behaves realistically, but fees, offices and requirements are
synthetic and must not be quoted as fact about the City of Butuan.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

REPO_ROOT = Path(__file__).resolve().parents[2]
CORPUS_DIR = REPO_ROOT / "tests" / "fixtures" / "corpus"
CATALOG_DIR = REPO_ROOT / "tests" / "fixtures" / "catalog"

LGU_NAME = "City of Butuan"

# --------------------------------------------------------------------------- #
# GATE 1 — ordinance register (CSV, prose path)
# --------------------------------------------------------------------------- #

ORDINANCE_REGISTER_HEADER = [
    "ordinance_no",
    "title",
    "doc_type",
    "approval_date",
    "effective_date",
    "expiry_date",
    "status",
    "issuing_body",
    "lgu_name",
    "supersedes",
]

#: Chosen to exercise every status branch in ``core.temporal.derive_status``:
#: an active ordinance, one superseded by a later one, one already expired, one
#: not yet effective as of the golden as-of date (2026-03-01), and one whose
#: dates the pipeline could not establish.
ORDINANCE_REGISTER_ROWS: list[list[str]] = [
    [
        "6815-2023",
        "An Ordinance Adopting the Meat Inspection Code of Butuan City",
        "ordinance",
        "2023-01-24",
        "2023-02-03",
        "",
        "active",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "817-1990;6332-2021",
    ],
    [
        "7095-2024",
        "An Ordinance Adopting the Sanitation Code of Butuan City",
        "ordinance",
        "2024-03-26",
        "2024-04-10",
        "",
        "active",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "3623-2010",
    ],
    [
        "3623-2010",
        "An Ordinance Adopting the Sanitation Code of Butuan City (2010)",
        "ordinance",
        "2010-06-15",
        "2010-06-25",
        "",
        "superseded",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "",
    ],
    [
        "9001-2019",
        "An Ordinance Granting a Temporary Market Stall Fee Holiday",
        "ordinance",
        "2019-08-01",
        "2019-08-11",
        "2020-12-31",
        "expired",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "",
    ],
    # Effective after the golden as-of date (2026-03-01). Status is recorded as
    # 'draft', which is what `derive_status` returns under the "derive" policy;
    # under the operator's "immediate" default this row is 'active' instead
    # (DECISIONS.md 2026-08-04-13). Both are asserted, so this row is the one
    # place the date-driven effectivity branch stays exercised.
    [
        "9002-2026",
        "An Ordinance Establishing the Butuan City Digital Services Charter",
        "ordinance",
        "2026-06-30",
        "2026-07-15",
        "",
        "draft",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "",
    ],
    [
        "9003-2025",
        "A Resolution Confirming the Annual Budget Calendar",
        "resolution",
        "2025-02-14",
        "",
        "",
        "unknown",
        "Sangguniang Panlungsod",
        LGU_NAME,
        "",
    ],
]

# --------------------------------------------------------------------------- #
# Phase 3 — service catalogs (structured path)
# --------------------------------------------------------------------------- #

#: English headers, the easy case for the mapping rules.
SERVICES_EN_HEADER = [
    "Service Name",
    "Description",
    "Responsible Office",
    "Fee",
    "Processing Time",
    "Requirements",
    "Who May Avail",
    "Contact",
    "Valid From",
    "Valid Until",
]

SERVICES_EN_ROWS: list[list[str]] = [
    [
        "New Business Permit",
        "Issuance of a mayor's permit for a newly registered business.",
        "Business Permits and Licensing Office",
        "PHP 1,200.00",
        "3 working days",
        "DTI or SEC registration; Barangay clearance; Lease contract or land title; Fire safety inspection certificate",
        "New business owners",
        "bplo@butuan.gov.ph",
        "2025-01-01",
        "",
    ],
    [
        "Business Permit Renewal",
        "Annual renewal of an existing mayor's permit.",
        "Business Permits and Licensing Office",
        "PHP 900.00",
        "2 working days",
        "Previous mayor's permit; Audited financial statement; Barangay clearance",
        "Existing business owners",
        "bplo@butuan.gov.ph",
        "2025-01-01",
        "",
    ],
    [
        "Sanitary Permit",
        "Health and sanitation clearance for food-handling establishments.",
        "City Health Office",
        "PHP 350.00",
        "5 working days",
        "Health certificates of all food handlers; Water potability test result",
        "Food establishment operators",
        "cho@butuan.gov.ph",
        "2024-04-10",
        "",
    ],
    [
        "Building Permit",
        "Authority to begin construction, renovation or demolition.",
        "Office of the Building Official",
        "PHP 2,500.00",
        "10 working days",
        "Signed building plans; Lot title or lease; Structural computation; Locational clearance",
        "Property owners and developers",
        "obo@butuan.gov.ph",
        "2023-11-29",
        "",
    ],
    [
        "Tricycle Franchise (MTOP)",
        "Motorized tricycle operator's permit issued under the Franchise Code.",
        "City Transportation and Traffic Management Department",
        "PHP 600.00",
        "7 working days",
        "Certificate of registration; Official receipt; Driver's licence; Barangay clearance",
        "Tricycle operators",
        "cttmd@butuan.gov.ph",
        "2024-07-03",
        "",
    ],
    [
        "Temporary Fuel Subsidy Claim",
        "One-time fuel subsidy for registered tricycle and motorela drivers.",
        "City Social Welfare and Development Office",
        "Free",
        "1 working day",
        "Valid MTOP; Driver's licence; Government-issued ID",
        "Registered tricycle and motorela drivers",
        "cswdo@butuan.gov.ph",
        "2026-03-25",
        "2026-12-31",
    ],
    # Deliberately lapsed: §9.2 step 5 requires valid_until in the past to set
    # active = false, and §9.3 asserts it never returns in "current" mode.
    [
        "COVID-19 Vaccination Certificate Reprint",
        "Reprinting of a vaccination certificate issued during the pandemic response.",
        "City Health Office",
        "Free",
        "1 working day",
        "Government-issued ID; Vaccination card",
        "Vaccinated residents",
        "cho@butuan.gov.ph",
        "2021-06-01",
        "2023-12-31",
    ],
]

#: The same domain with entirely different column names — Filipino labels, a
#: peso sign instead of "PHP", and a different column order. Importing this
#: alongside the English file is GATE 3 item 1: "import two CSVs with entirely
#: different columns → both map, both queryable".
SERVICES_FIL_HEADER = [
    "Pangalan ng Serbisyo",
    "Tanggapan",
    "Halaga",
    "Bayad na Dagdag",
    "Tagal ng Proseso",
    "Mga Kailangan",
    "Deskripsyon",
    "Petsa ng Simula",
    "Petsa ng Katapusan",
]

SERVICES_FIL_ROWS: list[list[str]] = [
    [
        "Sertipiko ng Kapanganakan",
        "Tanggapan ng Lokal na Rehistro ng Sibil",
        "₱150.00",
        "₱50.00",
        "1 araw ng trabaho",
        "Valid na ID; Pangalan ng magulang; Petsa ng kapanganakan",
        "Paglabas ng sertipikadong kopya ng talaan ng kapanganakan.",
        "2024-01-01",
        "",
    ],
    [
        "Sertipiko ng Kasal",
        "Tanggapan ng Lokal na Rehistro ng Sibil",
        "₱150.00",
        "₱50.00",
        "1 araw ng trabaho",
        "Valid na ID; Pangalan ng mag-asawa; Petsa ng kasal",
        "Paglabas ng sertipikadong kopya ng talaan ng kasal.",
        "2024-01-01",
        "",
    ],
    [
        "Clearance ng Barangay",
        "Tanggapan ng Barangay",
        "₱100.00",
        "₱0.00",
        "Kaparehong araw",
        "Patunay ng paninirahan; Valid na ID",
        "Clearance na nagpapatunay ng paninirahan sa barangay.",
        "2023-01-01",
        "",
    ],
    [
        "Permit sa Pagtatayo ng Bahay",
        "Tanggapan ng Opisyal ng Gusali",
        "₱2,500.00",
        "₱300.00",
        "10 araw ng trabaho",
        "Plano ng gusali; Titulo ng lupa; Lokasyonal na clearance",
        "Pahintulot upang simulan ang pagtatayo ng tirahan.",
        "2023-11-29",
        "",
    ],
    [
        "Pagpaparehistro ng Delayed na Kapanganakan",
        "Tanggapan ng Lokal na Rehistro ng Sibil",
        "Libre",
        "₱0.00",
        "3 araw ng trabaho",
        "Affidavit ng dalawang saksi; Baptismal certificate; School record",
        "Pagpaparehistro ng huling naitalang kapanganakan; suspendido ang bayad.",
        "2026-03-10",
        "",
    ],
]


# --------------------------------------------------------------------------- #
# LGU services + fee schedule (normalised pair)
# --------------------------------------------------------------------------- #

#: Two joinable tables rather than one wide one, because that is how LGU data
#: actually arrives: a Citizen's Charter listing services, and a separate
#: Revenue Code fee schedule. A service may carry several fee lines (base fee,
#: processing fee, surcharge), so the relationship is one-to-many and cannot be
#: flattened into a single "Fee" column without losing detail.
#:
#: ``service_code`` is the join key. ``requires_fee`` states whether the service
#: is expected to appear in the fee table at all; ``tests/unit/test_fixtures.py``
#: asserts referential integrity in both directions, so the two files cannot
#: drift apart.
LGU_SERVICES_HEADER = [
    "service_code",
    "service_name",
    "category",
    "office",
    "description",
    "requires_fee",
    "processing_time",
    "requirements",
    "who_may_avail",
    "legal_basis",
    "valid_from",
    "valid_until",
]

LGU_SERVICES_ROWS: list[list[str]] = [
    [
        "SVC-001",
        "New Business Permit",
        "Business",
        "Business Permits and Licensing Office",
        "Issuance of a mayor's permit for a newly registered business.",
        "yes",
        "3 working days",
        "DTI or SEC registration; Barangay clearance; Lease contract or land title; Fire safety inspection certificate",
        "New business owners",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-002",
        "Business Permit Renewal",
        "Business",
        "Business Permits and Licensing Office",
        "Annual renewal of an existing mayor's permit.",
        "yes",
        "2 working days",
        "Previous mayor's permit; Audited financial statement; Barangay clearance",
        "Existing business owners",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-003",
        "Sanitary Permit",
        "Health",
        "City Health Office",
        "Health and sanitation clearance for food-handling establishments.",
        "yes",
        "5 working days",
        "Health certificates of all food handlers; Water potability test result",
        "Food establishment operators",
        "7095-2024",
        "2024-04-10",
        "",
    ],
    [
        "SVC-004",
        "Health Certificate",
        "Health",
        "City Health Office",
        "Individual health clearance for food handlers and personal-service workers.",
        "yes",
        "1 working day",
        "Medical examination result; Chest X-ray; Stool examination",
        "Food handlers and service workers",
        "7095-2024",
        "2024-04-10",
        "",
    ],
    [
        "SVC-005",
        "Building Permit",
        "Construction",
        "Office of the Building Official",
        "Authority to begin construction, renovation or demolition.",
        "yes",
        "10 working days",
        "Signed building plans; Lot title or lease; Structural computation; Locational clearance",
        "Property owners and developers",
        "7038-2023",
        "2023-11-29",
        "",
    ],
    [
        "SVC-006",
        "Occupancy Permit",
        "Construction",
        "Office of the Building Official",
        "Certification that a completed structure may be occupied.",
        "yes",
        "7 working days",
        "Building permit; Certificate of completion; As-built plans",
        "Property owners",
        "7038-2023",
        "2023-11-29",
        "",
    ],
    [
        "SVC-007",
        "Meat Establishment Registration",
        "Health",
        "Office of the City Veterinarian",
        "Registration of a locally registered meat establishment.",
        "yes",
        "10 working days",
        "Business permit; Sanitary permit; Facility layout; Meat handler certificates",
        "Slaughterhouse and meat shop operators",
        "6815-2023",
        "2023-02-03",
        "",
    ],
    [
        "SVC-008",
        "Tricycle Franchise (MTOP)",
        "Transport",
        "City Transportation and Traffic Management Department",
        "Motorized tricycle operator's permit issued under the Franchise Code.",
        "yes",
        "7 working days",
        "Certificate of registration; Official receipt; Driver's licence; Barangay clearance",
        "Tricycle operators",
        "7121-2024",
        "2024-07-03",
        "",
    ],
    [
        "SVC-009",
        "Birth Certificate (Certified Copy)",
        "Civil Registry",
        "Office of the Local Civil Registrar",
        "Issuance of a certified copy of a registered birth record.",
        "yes",
        "1 working day",
        "Valid ID; Name of parents; Date of birth",
        "Residents",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    # Fee suspended by a real corpus ordinance — requires_fee is "no" and the
    # legal basis points at the suspending ordinance, which is exactly the kind
    # of temporal nuance the catalog has to represent.
    [
        "SVC-010",
        "Delayed Birth Registration",
        "Civil Registry",
        "Office of the Local Civil Registrar",
        "Registration of a birth recorded beyond the reglementary period. Fees are "
        "suspended under Ordinance 7340-2026.",
        "no",
        "3 working days",
        "Affidavit of two disinterested persons; Baptismal certificate; School record",
        "Unregistered residents",
        "7340-2026",
        "2026-03-10",
        "",
    ],
    [
        "SVC-011",
        "Barangay Clearance Verification",
        "Civil Registry",
        "Office of the City Administrator",
        "Verification of a clearance issued by a barangay.",
        "no",
        "Same day",
        "Barangay clearance; Valid ID",
        "Residents",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-012",
        "Senior Citizen ID",
        "Social Welfare",
        "City Social Welfare and Development Office",
        "Issuance of a senior citizen identification card and purchase booklet.",
        "no",
        "1 working day",
        "Birth certificate; Proof of residency; 1x1 photo",
        "Residents aged 60 and above",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-013",
        "One-Time Fuel Subsidy Claim",
        "Transport",
        "City Social Welfare and Development Office",
        "One-time fuel subsidy for registered tricycle and motorela drivers.",
        "no",
        "1 working day",
        "Valid MTOP; Driver's licence; Government-issued ID",
        "Registered tricycle and motorela drivers",
        "7341-2026",
        "2026-03-25",
        "2026-12-31",
    ],
    [
        "SVC-014",
        "Solid Waste Hauling Accreditation",
        "Environment",
        "City Environment and Natural Resources Office",
        "Accreditation of private solid-waste haulers.",
        "yes",
        "15 working days",
        "Business permit; Fleet registration; Disposal site agreement",
        "Waste hauling contractors",
        "7192-2024",
        "2024-12-21",
        "",
    ],
    # Lapsed service, for the §9.2 step 5 "valid_until in the past -> inactive"
    # rule and the §9.3 "never returns in current mode" assertion.
    [
        "SVC-015",
        "COVID-19 Vaccination Certificate Reprint",
        "Health",
        "City Health Office",
        "Reprinting of a vaccination certificate issued during the pandemic response.",
        "no",
        "1 working day",
        "Government-issued ID; Vaccination card",
        "Vaccinated residents",
        "6796-2022",
        "2021-06-01",
        "2023-12-31",
    ],
]

#: One row per fee component. Services with several components appear several
#: times — a building permit has a base fee, a processing fee and a per-square-
#: metre component, and collapsing those into one number would misstate the cost.
LGU_SERVICE_FEES_HEADER = [
    "service_code",
    "fee_code",
    "fee_name",
    "fee_type",
    "amount_php",
    "unit",
    "legal_basis",
    "effective_date",
    "remarks",
]

LGU_SERVICE_FEES_ROWS: list[list[str]] = [
    [
        "SVC-001",
        "FEE-001",
        "Mayor's permit fee",
        "base",
        "1200.00",
        "per year",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-001",
        "FEE-002",
        "Business plate and sticker",
        "processing",
        "180.00",
        "per plate",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-001",
        "FEE-003",
        "Zoning clearance fee",
        "processing",
        "300.00",
        "per application",
        "7223-2025",
        "2025-03-26",
        "",
    ],
    [
        "SVC-002",
        "FEE-004",
        "Renewal fee",
        "base",
        "900.00",
        "per year",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-002",
        "FEE-005",
        "Late renewal surcharge",
        "surcharge",
        "225.00",
        "per month",
        "6796-2022",
        "2023-01-01",
        "25% of the renewal fee, charged per month of delay",
    ],
    [
        "SVC-003",
        "FEE-006",
        "Sanitary permit fee",
        "base",
        "350.00",
        "per year",
        "7095-2024",
        "2024-04-10",
        "",
    ],
    [
        "SVC-004",
        "FEE-007",
        "Health certificate fee",
        "base",
        "120.00",
        "per person, per year",
        "7095-2024",
        "2024-04-10",
        "",
    ],
    [
        "SVC-004",
        "FEE-008",
        "Laboratory examination fee",
        "processing",
        "250.00",
        "per person",
        "7095-2024",
        "2024-04-10",
        "",
    ],
    [
        "SVC-005",
        "FEE-009",
        "Building permit base fee",
        "base",
        "500.00",
        "per application",
        "7038-2023",
        "2023-11-29",
        "",
    ],
    [
        "SVC-005",
        "FEE-010",
        "Floor area assessment",
        "base",
        "12.50",
        "per sq m",
        "7038-2023",
        "2023-11-29",
        "Residential rate; commercial rates are higher",
    ],
    [
        "SVC-005",
        "FEE-011",
        "Plan review fee",
        "processing",
        "350.00",
        "per application",
        "7038-2023",
        "2023-11-29",
        "",
    ],
    [
        "SVC-006",
        "FEE-012",
        "Occupancy permit fee",
        "base",
        "500.00",
        "per application",
        "7038-2023",
        "2023-11-29",
        "",
    ],
    [
        "SVC-007",
        "FEE-013",
        "Meat establishment registration fee",
        "base",
        "1500.00",
        "per year",
        "6815-2023",
        "2023-02-03",
        "",
    ],
    [
        "SVC-007",
        "FEE-014",
        "Ante-mortem inspection",
        "processing",
        "45.00",
        "per head, cattle",
        "6815-2023",
        "2023-02-03",
        "",
    ],
    [
        "SVC-007",
        "FEE-015",
        "Post-mortem inspection",
        "processing",
        "60.00",
        "per head, cattle",
        "6815-2023",
        "2023-02-03",
        "",
    ],
    [
        "SVC-008",
        "FEE-016",
        "Franchise fee (MTOP)",
        "base",
        "600.00",
        "per year",
        "7121-2024",
        "2024-07-03",
        "",
    ],
    [
        "SVC-008",
        "FEE-017",
        "Tricycle sticker",
        "processing",
        "80.00",
        "per unit",
        "7121-2024",
        "2024-07-03",
        "",
    ],
    [
        "SVC-008",
        "FEE-018",
        "Late franchise renewal penalty",
        "penalty",
        "150.00",
        "per year",
        "7121-2024",
        "2024-07-03",
        "",
    ],
    [
        "SVC-009",
        "FEE-019",
        "Certified copy fee",
        "base",
        "150.00",
        "per copy",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-009",
        "FEE-020",
        "Documentary stamp",
        "processing",
        "50.00",
        "per copy",
        "6796-2022",
        "2023-01-01",
        "",
    ],
    [
        "SVC-014",
        "FEE-021",
        "Hauler accreditation fee",
        "base",
        "2500.00",
        "per year",
        "7192-2024",
        "2024-12-21",
        "",
    ],
    [
        "SVC-014",
        "FEE-022",
        "Per-vehicle accreditation",
        "processing",
        "400.00",
        "per vehicle",
        "7192-2024",
        "2024-12-21",
        "",
    ],
]


# --------------------------------------------------------------------------- #
# Writers
# --------------------------------------------------------------------------- #


def write_csv(path: Path, header: list[str], rows: list[list[str]], *, encoding: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # newline="" per the csv module contract; without it Excel-authored files
    # round-trip with blank lines on some platforms.
    with path.open("w", newline="", encoding=encoding) as fh:
        writer = csv.writer(fh, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(header)
        writer.writerows(rows)
    print(f"  wrote {path.relative_to(REPO_ROOT)}  ({len(rows)} rows, {encoding})")


def _style_sheet(ws, header: list[str], widths: list[int]) -> None:
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(vertical="top", wrap_text=True)
    for idx, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width
    ws.freeze_panes = "A2"


def write_ordinance_xlsx(path: Path) -> None:
    """Multi-sheet, table-heavy XLSX for the §7.1 prose path.

    Two sheets means the parser's "one logical document per sheet" rule gets
    exercised, and the trailing blank row and column verify that empty rows and
    columns are skipped rather than emitted as empty chunks.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()

    ws = wb.active
    ws.title = "Ordinance Register"
    ws.append(ORDINANCE_REGISTER_HEADER)
    # A genuine gap row *between* data rows, not a trailing one: openpyxl drops
    # all-empty trailing rows on save, and a gap only tests "skip empty rows"
    # if real data follows it.
    for row in ORDINANCE_REGISTER_ROWS[:-1]:
        ws.append(row)
    ws.append([None] * len(ORDINANCE_REGISTER_HEADER))
    ws.append(ORDINANCE_REGISTER_ROWS[-1])
    _style_sheet(ws, ORDINANCE_REGISTER_HEADER, [14, 58, 12, 14, 14, 12, 12, 24, 16, 20])

    fees = wb.create_sheet("Fee Schedule")
    fee_header = ["ordinance_no", "fee_item", "unit", "amount_php", "effective_date"]
    fee_rows = [
        ["6815-2023", "Ante-mortem inspection", "per head, large cattle", 45.00, "2023-02-03"],
        ["6815-2023", "Post-mortem inspection", "per head, large cattle", 60.00, "2023-02-03"],
        ["6815-2023", "Ante-mortem inspection", "per head, swine", 25.00, "2023-02-03"],
        ["6815-2023", "Meat stamping", "per carcass", 15.00, "2023-02-03"],
        ["7095-2024", "Sanitary permit, food establishment", "per year", 350.00, "2024-04-10"],
        ["7095-2024", "Health certificate", "per person, per year", 120.00, "2024-04-10"],
        ["7038-2023", "Building permit, residential", "per sq m", 12.50, "2023-11-29"],
        ["7038-2023", "Occupancy permit, residential", "flat", 500.00, "2023-11-29"],
    ]
    fees.append(fee_header)
    for row in fee_rows:
        fees.append(row)
    for row in fees.iter_rows(min_row=2, min_col=4, max_col=4):
        for cell in row:
            cell.number_format = "#,##0.00"
    _style_sheet(fees, fee_header, [14, 38, 24, 14, 14])

    wb.save(path)
    print(
        f"  wrote {path.relative_to(REPO_ROOT)}  "
        f"(2 sheets, {len(ORDINANCE_REGISTER_ROWS)} + {len(fee_rows)} rows)"
    )


def write_catalog_xlsx(path: Path) -> None:
    """Phase 3 catalog source in XLSX form, with a third column vocabulary.

    "Amount" here, "Fee" in the English CSV, "Halaga" in the Filipino one —
    three spellings of one semantic role, which is exactly what §9.2's mapping
    rules must collapse.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Permits"

    header = [
        "Permit Type",
        "Issuing Department",
        "Amount",
        "Turnaround",
        "Documentary Requirements",
        "Eligibility",
        "Start Date",
        "End Date",
        "Active",
    ]
    rows = [
        [
            "Zoning / Locational Clearance",
            "City Planning and Development Office",
            800.00,
            "5 working days",
            "Lot plan; Land title; Vicinity map",
            "Property owners",
            "2023-01-01",
            None,
            True,
        ],
        [
            "Fire Safety Inspection Certificate",
            "Bureau of Fire Protection - Butuan",
            300.00,
            "3 working days",
            "Building permit; Electrical inspection certificate",
            "Building owners and occupants",
            "2023-01-01",
            None,
            True,
        ],
        [
            "Environmental Compliance Clearance",
            "City Environment and Natural Resources Office",
            1500.00,
            "15 working days",
            "Project description; Waste management plan",
            "Project proponents",
            "2024-12-21",
            None,
            True,
        ],
        [
            "Market Stall Lease",
            "Office of the City Economic Enterprises",
            450.00,
            "7 working days",
            "Barangay clearance; Health certificate; Community tax certificate",
            "Market vendors",
            "2022-01-01",
            None,
            True,
        ],
        [
            "Temporary Sidewalk Vending Permit",
            "Office of the City Economic Enterprises",
            200.00,
            "2 working days",
            "Barangay clearance; Valid ID",
            "Ambulant vendors",
            "2024-11-01",
            "2025-01-15",
            False,
        ],
    ]
    ws.append(header)
    for row in rows:
        ws.append(row)
    for row in ws.iter_rows(min_row=2, min_col=3, max_col=3):
        for cell in row:
            cell.number_format = "#,##0.00"
    _style_sheet(ws, header, [34, 42, 12, 18, 52, 30, 12, 12, 8])

    wb.save(path)
    print(f"  wrote {path.relative_to(REPO_ROOT)}  (1 sheet, {len(rows)} rows)")


def main() -> int:
    print("GATE 1 prose-path fixtures ->", CORPUS_DIR.relative_to(REPO_ROOT))
    write_csv(
        CORPUS_DIR / "ordinance_register.csv",
        ORDINANCE_REGISTER_HEADER,
        ORDINANCE_REGISTER_ROWS,
        encoding="utf-8",
    )
    write_ordinance_xlsx(CORPUS_DIR / "ordinance_register.xlsx")

    print("Phase 3 catalog fixtures ->", CATALOG_DIR.relative_to(REPO_ROOT))
    write_csv(
        CATALOG_DIR / "services_catalog_en.csv",
        SERVICES_EN_HEADER,
        SERVICES_EN_ROWS,
        encoding="utf-8",
    )
    # utf-8-sig on purpose: Excel on Windows writes a BOM, and §7.1 requires the
    # CSV parser to sniff utf-8 / utf-8-sig / latin-1. This fixture is the one
    # that proves the BOM path works.
    write_csv(
        CATALOG_DIR / "services_catalog_fil.csv",
        SERVICES_FIL_HEADER,
        SERVICES_FIL_ROWS,
        encoding="utf-8-sig",
    )
    write_catalog_xlsx(CATALOG_DIR / "permits_catalog.xlsx")

    print("LGU services + fee schedule ->", CATALOG_DIR.relative_to(REPO_ROOT))
    write_csv(
        CATALOG_DIR / "lgu_services.csv",
        LGU_SERVICES_HEADER,
        LGU_SERVICES_ROWS,
        encoding="utf-8",
    )
    write_csv(
        CATALOG_DIR / "lgu_service_fees.csv",
        LGU_SERVICE_FEES_HEADER,
        LGU_SERVICE_FEES_ROWS,
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
