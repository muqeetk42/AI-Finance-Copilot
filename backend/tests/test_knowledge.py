"""Offline automated tests for Phase 4.1 authoritative financial knowledge base.

All tests operate strictly on local files and temporary fixtures — zero live
network requests, zero Groq API calls, and strict architectural isolation checks.
"""

from __future__ import annotations

import ast
from datetime import date
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest
from pydantic import ValidationError

from app.knowledge import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    FinancialCategory,
    FreshnessType,
    Jurisdiction,
    KnowledgeBaseLoadError,
    KnowledgeCatalog,
    KnowledgeDocumentMetadata,
    MAX_DOCUMENT_CONTENT_BYTES,
    ReviewStatus,
    compute_content_sha256,
    currency_symbol_establishes_jurisdiction,
    load_knowledge_base_from_directory,
    resolve_safe_document_path,
)


# ------------------------------------------------------------------------------
# Local Fixture Helpers (Zero Network / Zero Live APIs)
# ------------------------------------------------------------------------------


def _build_valid_doc_entry(
    *,
    document_id: str,
    relative_file_path: str,
    content: str,
    title: str = "Sample Authoritative Financial Guide",
    publisher: str = "U.S. Securities and Exchange Commission (Investor.gov)",
    canonical_source_url: str = "https://www.investor.gov/sample-guide",
    source_domain: str = "www.investor.gov",
    category: str = "personal_budgeting_and_saving",
    content_type: str = "official_html_excerpt",
    jurisdiction: str = "jurisdiction_neutral",
    freshness_type: str = "evergreen",
    applicable_tax_or_financial_year: str = "not_applicable",
    publication_date: str = "unknown",
    last_updated_date: str = "unknown",
    retrieval_date: str = "2026-12-12",
    effective_from: str = "not_applicable",
    effective_until: str = "not_applicable",
    version: str = "1.0.0",
    review_status: str = "pending_human_review",
    supersedes_document_id: str | None = None,
    source_disagreement_note: str | None = None,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "document_id": document_id,
        "title": title,
        "publisher": publisher,
        "canonical_source_url": canonical_source_url,
        "source_domain": source_domain,
        "category": category,
        "content_type": content_type,
        "language": "en",
        "jurisdiction": jurisdiction,
        "freshness_type": freshness_type,
        "applicable_tax_or_financial_year": applicable_tax_or_financial_year,
        "publication_date": publication_date,
        "last_updated_date": last_updated_date,
        "retrieval_date": retrieval_date,
        "effective_from": effective_from,
        "effective_until": effective_until,
        "version": version,
        "content_checksum_sha256": compute_content_sha256(content),
        "source_references": ["Section 1: Overview"],
        "review_status": review_status,
        "usage_and_licensing": "Public domain educational excerpt for offline testing.",
        "known_limitations": ["Educational fixture only; not individualized advice."],
        "relative_file_path": relative_file_path,
        "topics": ["test_fixture"],
    }
    if supersedes_document_id is not None:
        entry["supersedes_document_id"] = supersedes_document_id
    if source_disagreement_note is not None:
        entry["source_disagreement_note"] = source_disagreement_note
    return entry


def _write_fixture_kb(
    base_dir: Path,
    documents: list[dict[str, Any]],
    files: dict[str, str | bytes],
    acquisition_failures: list[dict[str, Any]] | None = None,
) -> Path:
    docs_root = base_dir / "documents"
    docs_root.mkdir(parents=True, exist_ok=True)
    for rel_path, body in files.items():
        target = docs_root / rel_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            target.write_bytes(body)
        else:
            target.write_text(body, encoding="utf-8", newline="\n")

    manifest_payload = {
        "manifest_version": "1.0.0",
        "updated_date": "2026-12-12",
        "documents": documents,
        "acquisition_failures": acquisition_failures or [],
    }
    (base_dir / "manifest.json").write_text(
        json.dumps(manifest_payload, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return base_dir


SAMPLE_BODY_A = (
    "# Budgeting Basics\n\n"
    "Tracking monthly income and essential living expenses establishes a clear baseline "
    "before saving or investing for long-term financial goals.\n"
)
SAMPLE_BODY_B = (
    "# Indian Tax Residency\n\n"
    "Under Section 6 of the Income Tax Act, 1961, Indian tax residency depends on "
    "physical presence days during the previous financial year rather than currency.\n"
)
SAMPLE_BODY_C = (
    "# U.S. Capital Gains Overview\n\n"
    "Under U.S. federal rules, assets held for more than one year generally qualify "
    "as long-term capital gains subject to tax-year specific brackets.\n"
)


# ------------------------------------------------------------------------------
# 1. Production Curated Knowledge Base Integrity Tests
# ------------------------------------------------------------------------------


def test_production_knowledge_base_loads_cleanly_with_all_20_verified_documents() -> None:
    """Confirm the actual curated backend/data/knowledge catalog validates with 0 errors."""
    catalog = KnowledgeCatalog.from_directory(
        DEFAULT_KNOWLEDGE_DATA_DIR,
        as_of_date=date(2026, 12, 12),
        strict=True,
    )
    report = catalog.validation_report

    assert report.is_valid is True
    assert report.total_documents == 20
    assert report.valid_documents == 20
    assert report.invalid_documents == 0
    assert len(catalog) == 20
    assert len(catalog.list_document_ids()) == 20
    assert len(catalog.list_categories()) == len(FinancialCategory)
    assert report.duplicate_document_ids == []
    assert report.duplicate_content_groups == []
    assert report.acquisition_failure_count == 3

    # Verify all five official publishers are represented.
    assert set(report.publisher_distribution.keys()) == {
        "Income Tax Department of India",
        "Reserve Bank of India (RBI)",
        "Securities and Exchange Board of India (SEBI Investor Education)",
        "U.S. Internal Revenue Service (IRS)",
        "U.S. Securities and Exchange Commission (Investor.gov)",
    }

    # No document may claim manual human approval unless human review occurred.
    assert report.review_status_distribution == {
        ReviewStatus.PENDING_HUMAN_REVIEW.value: 20
    }

    # Verify real-world historical expiration & unknown effective-date safeguards:
    # - IRS Topic 409 explicitly states Tax Year 2025 -> expired on 2026-12-12.
    # - RBI 2009 Housing Loans FAQ has unknown effective_until -> NOT currently applicable.
    # - Income Tax India AY 2026-27 docs cover 2025-04-01..2027-03-31 -> currently applicable.
    irs_409 = catalog.get_document("irs-capital-gains-topic409-v1")
    assert irs_409 is not None
    assert irs_409.metadata.is_expired(date(2026, 12, 12)) is True
    assert irs_409.metadata.is_currently_applicable(date(2026, 12, 12)) is False

    rbi_2009 = catalog.get_document("rbi-housing-loans-faq-v1")
    assert rbi_2009 is not None
    assert rbi_2009.metadata.publication_date == date(2009, 11, 10)
    assert rbi_2009.metadata.is_currently_applicable(date(2026, 12, 12)) is False

    in_tax_ay26 = catalog.get_document("incometax-in-salaried-ay2026-27-v1")
    assert in_tax_ay26 is not None
    assert in_tax_ay26.metadata.jurisdiction == Jurisdiction.INDIA
    # Indian AY filing period is not silently equated to statutory effective_from/effective_until:
    assert in_tax_ay26.metadata.effective_from == "unknown"
    assert in_tax_ay26.metadata.effective_until == "unknown"
    assert in_tax_ay26.metadata.matches_requested_tax_year("AY 2026-27") is True
    assert in_tax_ay26.metadata.matches_requested_tax_year("FY 2025-26") is True
    assert len(in_tax_ay26.metadata.metadata_review_flags) >= 1


# ------------------------------------------------------------------------------
# 2. Strict Metadata, Approved Domain, Jurisdiction & Date Validation Tests
# ------------------------------------------------------------------------------


def test_unapproved_source_domain_and_http_urls_are_rejected() -> None:
    """Reject random blogs, social media domains, non-HTTPS URLs, and host mismatches."""
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="blog-tips-v1",
                relative_file_path="misc/blog.md",
                content=SAMPLE_BODY_A,
                canonical_source_url="https://randomfinanceblog.example/tips",
                source_domain="randomfinanceblog.example",
            )
        )

    # Non-HTTPS URL rejected even on an approved domain.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="sec-http-v1",
                relative_file_path="sec/http.md",
                content=SAMPLE_BODY_A,
                canonical_source_url="http://www.investor.gov/sample-guide",
                source_domain="www.investor.gov",
            )
        )

    # Mismatched URL host vs source_domain rejected.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="mismatch-host-v1",
                relative_file_path="sec/mismatch.md",
                content=SAMPLE_BODY_A,
                canonical_source_url="https://www.irs.gov/taxtopics/tc409",
                source_domain="www.investor.gov",
            )
        )


def test_sovereign_jurisdiction_boundaries_and_currency_symbol_policy() -> None:
    """Enforce India-only / US-only domain boundaries and currency-symbol non-inference."""
    # Income Tax India cannot be marked jurisdiction_neutral or US.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="in-tax-wrong-jur-v1",
                relative_file_path="in/tax.md",
                content=SAMPLE_BODY_B,
                canonical_source_url="https://www.incometax.gov.in/sample",
                source_domain="www.incometax.gov.in",
                jurisdiction="jurisdiction_neutral",
            )
        )

    # US IRS cannot be marked India or jurisdiction_neutral.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="us-irs-wrong-jur-v1",
                relative_file_path="us/tax.md",
                content=SAMPLE_BODY_C,
                canonical_source_url="https://www.irs.gov/sample",
                source_domain="www.irs.gov",
                jurisdiction="in",
            )
        )

    # Currency symbols never establish jurisdiction or tax residency.
    assert currency_symbol_establishes_jurisdiction("$") is False
    assert currency_symbol_establishes_jurisdiction("₹") is False
    assert currency_symbol_establishes_jurisdiction("USD") is False
    assert currency_symbol_establishes_jurisdiction("INR") is False


def test_unknown_dates_and_date_consistency_rules() -> None:
    """Verify explicit 'unknown' dates, rejection of None/inconsistent dates, and freshness rules."""
    # Missing/None date rejected — must explicitly pass 'unknown'.
    bad_none = _build_valid_doc_entry(
        document_id="missing-date-v1",
        relative_file_path="sec/missing.md",
        content=SAMPLE_BODY_A,
    )
    bad_none["publication_date"] = None
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(bad_none)

    # Effective end date before start date rejected.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="bad-effective-range-v1",
                relative_file_path="irs/bad.md",
                content=SAMPLE_BODY_C,
                canonical_source_url="https://www.irs.gov/sample",
                source_domain="www.irs.gov",
                jurisdiction="us",
                freshness_type="time_sensitive",
                effective_from="2026-01-01",
                effective_until="2025-12-31",
            )
        )

    # Publication date in the future relative to retrieval_date rejected.
    with pytest.raises(ValidationError):
        KnowledgeDocumentMetadata.model_validate(
            _build_valid_doc_entry(
                document_id="future-pub-v1",
                relative_file_path="sec/future.md",
                content=SAMPLE_BODY_A,
                publication_date="2027-01-01",
                retrieval_date="2026-12-12",
            )
        )

    # Time-sensitive regulatory doc with unknown effective dates MUST NOT be treated as current
    # even when retrieval_date is today!
    time_sensitive_unknown = KnowledgeDocumentMetadata.model_validate(
        _build_valid_doc_entry(
            document_id="irs-unknown-eff-v1",
            relative_file_path="irs/unknown.md",
            content=SAMPLE_BODY_C,
            canonical_source_url="https://www.irs.gov/sample",
            source_domain="www.irs.gov",
            jurisdiction="us",
            freshness_type="time_sensitive",
            applicable_tax_or_financial_year="unknown",
            retrieval_date="2026-12-12",
            effective_from="unknown",
            effective_until="unknown",
        )
    )
    assert time_sensitive_unknown.has_unknown_dates() is True
    assert time_sensitive_unknown.is_currently_applicable(date(2026, 12, 12)) is False


# ------------------------------------------------------------------------------
# 3. Filtering, Versioning, Expired/Superseded & Review Status Tests
# ------------------------------------------------------------------------------


def test_catalog_filtering_jurisdiction_dates_review_status_and_version_lineage(
    tmp_path: Path,
) -> None:
    """Verify multi-axis filtering, expired/superseded handling, and version preservation."""
    doc_neutral = _build_valid_doc_entry(
        document_id="neutral-budget-v1",
        relative_file_path="neutral.md",
        content=SAMPLE_BODY_A,
        jurisdiction="jurisdiction_neutral",
        freshness_type="evergreen",
        review_status="approved",
    )
    doc_in_v1 = _build_valid_doc_entry(
        document_id="in-tax-ay2025-26-v1",
        relative_file_path="in_v1.md",
        content=SAMPLE_BODY_B,
        publisher="Income Tax Department of India",
        canonical_source_url="https://www.incometax.gov.in/ay25",
        source_domain="www.incometax.gov.in",
        category="taxation_and_jurisdiction",
        jurisdiction="in",
        freshness_type="time_sensitive",
        applicable_tax_or_financial_year="AY 2025-26",
        effective_from="2024-04-01",
        effective_until="2026-03-31",
        version="1.0.0",
        review_status="superseded",
    )
    doc_in_v2 = _build_valid_doc_entry(
        document_id="in-tax-ay2026-27-v2",
        relative_file_path="in_v2.md",
        content=SAMPLE_BODY_B + "\nUpdated for AY 2026-27.\n",
        publisher="Income Tax Department of India",
        canonical_source_url="https://www.incometax.gov.in/ay26",
        source_domain="www.incometax.gov.in",
        category="taxation_and_jurisdiction",
        jurisdiction="in",
        freshness_type="time_sensitive",
        applicable_tax_or_financial_year="AY 2026-27",
        effective_from="2025-04-01",
        effective_until="2027-03-31",
        version="2.0.0",
        review_status="approved",
        supersedes_document_id="in-tax-ay2025-26-v1",
        source_disagreement_note="Portal summary differs slightly from Finance Act text; retain for human review.",
    )
    doc_us_expired = _build_valid_doc_entry(
        document_id="us-capgains-2024-v1",
        relative_file_path="us_2024.md",
        content=SAMPLE_BODY_C,
        publisher="U.S. Internal Revenue Service (IRS)",
        canonical_source_url="https://www.irs.gov/taxtopics/tc409",
        source_domain="www.irs.gov",
        category="taxation_and_jurisdiction",
        jurisdiction="us",
        freshness_type="time_sensitive",
        applicable_tax_or_financial_year="Tax Year 2024",
        effective_from="2024-01-01",
        effective_until="2024-12-31",
        review_status="pending_human_review",
    )

    kb_dir = _write_fixture_kb(
        tmp_path,
        documents=[doc_neutral, doc_in_v1, doc_in_v2, doc_us_expired],
        files={
            "neutral.md": SAMPLE_BODY_A,
            "in_v1.md": SAMPLE_BODY_B,
            "in_v2.md": SAMPLE_BODY_B + "\nUpdated for AY 2026-27.\n",
            "us_2024.md": SAMPLE_BODY_C,
        },
    )

    catalog = KnowledgeCatalog.from_directory(kb_dir, as_of_date=date(2026, 12, 12), strict=True)
    assert catalog.validation_report.expired_or_superseded_documents == 2

    # Source disagreement is preserved as a governance warning rather than silently discarded.
    warning_codes = {w.code for w in catalog.validation_report.issues if w.severity == "warning"}
    assert "source_disagreement_preserved" in warning_codes

    # Strict India filter excludes US and jurisdiction_neutral unless opted in.
    in_only = catalog.filter_documents(jurisdiction=Jurisdiction.INDIA, include_expired=False)
    assert [d.metadata.document_id for d in in_only] == ["in-tax-ay2026-27-v2"]

    in_plus_neutral = catalog.filter_documents(
        jurisdiction=Jurisdiction.INDIA,
        include_jurisdiction_neutral=True,
        only_currently_applicable=True,
    )
    assert {d.metadata.document_id for d in in_plus_neutral} == {
        "in-tax-ay2026-27-v2",
        "neutral-budget-v1",
    }

    # Historical as-of date filtering restores AY 2025-26 / Tax Year 2024 applicability cleanly.
    us_in_2024 = catalog.filter_documents(
        jurisdiction=Jurisdiction.US,
        as_of_date=date(2024, 6, 15),
        only_currently_applicable=True,
    )
    assert [d.metadata.document_id for d in us_in_2024] == ["us-capgains-2024-v1"]

    # Review status filter separates approved from unreviewed.
    approved_docs = catalog.filter_documents(review_status=ReviewStatus.APPROVED)
    assert {d.metadata.document_id for d in approved_docs} == {
        "neutral-budget-v1",
        "in-tax-ay2026-27-v2",
    }

    # Version filter and lineage tracking preserve historical versions without overwriting.
    v2_docs = catalog.filter_documents(version="2.0.0")
    assert [d.metadata.document_id for d in v2_docs] == ["in-tax-ay2026-27-v2"]
    lineage = catalog.get_version_lineage("in-tax-ay2026-27-v2")
    assert [d.metadata.document_id for d in lineage] == [
        "in-tax-ay2026-27-v2",
        "in-tax-ay2025-26-v1",
    ]


# ------------------------------------------------------------------------------
# 4. Integrity, Duplicate, Checksum, Malformed, Empty & Path-Traversal Tests
# ------------------------------------------------------------------------------


def test_detects_duplicate_ids_duplicate_content_checksum_mismatch_and_empty_docs(
    tmp_path: Path,
) -> None:
    """Confirm validator flags duplicate IDs, duplicate content, tampered checksums, and empty files."""
    # Case A: Duplicate IDs + duplicate content across distinct IDs.
    dup_dir = tmp_path / "dups"
    doc1 = _build_valid_doc_entry(
        document_id="doc-alpha-v1",
        relative_file_path="a.md",
        content=SAMPLE_BODY_A,
    )
    doc2_same_content = _build_valid_doc_entry(
        document_id="doc-beta-v1",
        relative_file_path="b.md",
        content=SAMPLE_BODY_A,  # Identical content to doc-alpha-v1
    )
    _write_fixture_kb(
        dup_dir,
        documents=[doc1, doc1, doc2_same_content],
        files={"a.md": SAMPLE_BODY_A, "b.md": SAMPLE_BODY_A},
    )
    _, _, dup_report = load_knowledge_base_from_directory(dup_dir)
    assert dup_report.is_valid is False
    assert dup_report.duplicate_document_ids == ["doc-alpha-v1"]
    assert ["doc-alpha-v1", "doc-beta-v1"] in dup_report.duplicate_content_groups

    # Case B: Checksum mismatch (file modified after manifest hash).
    tamper_dir = tmp_path / "tamper"
    _write_fixture_kb(
        tamper_dir,
        documents=[doc1],
        files={"a.md": SAMPLE_BODY_A + "\nTampered byte.\n"},
    )
    _, _, tamper_report = load_knowledge_base_from_directory(tamper_dir)
    assert tamper_report.is_valid is False
    assert any(i.code == "checksum_mismatch" for i in tamper_report.issues)

    # Case C: Empty file & oversized file rejected.
    empty_dir = tmp_path / "empty"
    doc_empty = _build_valid_doc_entry(
        document_id="doc-empty-v1",
        relative_file_path="empty.md",
        content="   \n  ",
    )
    doc_huge = _build_valid_doc_entry(
        document_id="doc-huge-v1",
        relative_file_path="huge.md",
        content="x" * (MAX_DOCUMENT_CONTENT_BYTES + 100),
    )
    _write_fixture_kb(
        empty_dir,
        documents=[doc_empty, doc_huge],
        files={
            "empty.md": "   \n  ",
            "huge.md": "x" * (MAX_DOCUMENT_CONTENT_BYTES + 100),
        },
    )
    _, _, size_report = load_knowledge_base_from_directory(empty_dir)
    assert size_report.is_valid is False
    error_codes = {i.code for i in size_report.issues if i.severity == "error"}
    assert "empty_document_content" in error_codes
    assert "document_too_large" in error_codes


def test_detects_malformed_manifest_missing_file_and_path_traversal(tmp_path: Path) -> None:
    """Reject malformed JSON manifests, missing files, and all path traversal vectors."""
    # Malformed JSON manifest.
    bad_json_dir = tmp_path / "bad_json"
    bad_json_dir.mkdir()
    (bad_json_dir / "manifest.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(KnowledgeBaseLoadError):
        load_knowledge_base_from_directory(bad_json_dir, strict=True)

    # Direct path traversal unit checks.
    docs_root = tmp_path / "sandbox_docs"
    docs_root.mkdir()
    for unsafe_path in (
        "../secret.env",
        "sec/../../outside.md",
        "/etc/passwd",
        "C:\\Windows\\win.ini",
        "sec\\nested.md",
        "",
    ):
        with pytest.raises(ValueError):
            resolve_safe_document_path(docs_root, unsafe_path)

    # Path traversal inside manifest.json is blocked cleanly.
    traversal_dir = tmp_path / "traversal_kb"
    bad_doc = _build_valid_doc_entry(
        document_id="doc-escape-v1",
        relative_file_path="sec/placeholder.md",
        content=SAMPLE_BODY_A,
    )
    bad_doc["relative_file_path"] = "../manifest.json"
    _write_fixture_kb(traversal_dir, documents=[bad_doc], files={})
    _, _, trav_report = load_knowledge_base_from_directory(traversal_dir)
    assert trav_report.is_valid is False
    assert any(i.code == "path_traversal_rejected" for i in trav_report.issues)

    # Missing referenced file flagged cleanly.
    missing_dir = tmp_path / "missing_file_kb"
    valid_doc = _build_valid_doc_entry(
        document_id="doc-missing-file-v1",
        relative_file_path="sec/does_not_exist.md",
        content=SAMPLE_BODY_A,
    )
    _write_fixture_kb(missing_dir, documents=[valid_doc], files={})
    _, _, missing_report = load_knowledge_base_from_directory(missing_dir)
    assert missing_report.is_valid is False
    assert any(i.code == "missing_document_file" for i in missing_report.issues)


# ------------------------------------------------------------------------------
# 5. Architectural Isolation & Standalone CLI Validator Tests
# ------------------------------------------------------------------------------


def test_knowledge_package_is_strictly_isolated_from_llm_routes_and_finance() -> None:
    """AST inspection ensures zero Groq, FastAPI, httpx, finance, tools, or eval imports."""
    knowledge_pkg_dir = Path(__file__).resolve().parents[1] / "app" / "knowledge"
    forbidden_roots = {
        "groq",
        "fastapi",
        "starlette",
        "httpx",
        "requests",
        "urllib3",
        "langchain",
        "langgraph",
        "chromadb",
        "faiss",
    }
    forbidden_internal_prefixes = (
        "app.llm",
        "app.api",
        "app.services",
        "app.finance",
        "app.tools",
    )

    py_files = list(knowledge_pkg_dir.glob("*.py"))
    assert len(py_files) >= 5

    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in forbidden_roots, f"Forbidden import '{alias.name}' in {py_file.name}"
                    assert not alias.name.startswith(forbidden_internal_prefixes), (
                        f"Forbidden internal coupling '{alias.name}' in {py_file.name}"
                    )
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in forbidden_roots, f"Forbidden import '{node.module}' in {py_file.name}"
                assert not node.module.startswith(forbidden_internal_prefixes), (
                    f"Forbidden internal coupling '{node.module}' in {py_file.name}"
                )
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert node.func.id not in {"eval", "exec", "__import__"}, (
                    f"Dynamic execution '{node.func.id}' disallowed in {py_file.name}"
                )


def test_standalone_validate_knowledge_base_cli_runs_cleanly_offline() -> None:
    """Run backend/scripts/validate_knowledge_base.py --json offline and check output."""
    script_path = Path(__file__).resolve().parents[1] / "scripts" / "validate_knowledge_base.py"
    completed = subprocess.run(
        [sys.executable, str(script_path), "--as-of", "2026-12-12", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    payload = json.loads(completed.stdout)
    assert payload["is_valid"] is True
    assert payload["total_documents"] == 20
    assert payload["valid_documents"] == 20
    assert payload["acquisition_failure_count"] == 3
