"""Lightweight local KnowledgeCatalog supporting jurisdiction, freshness, and review filtering.

Completely independent from Groq, FastAPI routes, financial calculators, embeddings,
and vector databases. Designed to become the authoritative local source layer for
Phase 4.2 chunking and jurisdiction-aware retrieval.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.knowledge.loader import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    load_knowledge_base_from_directory,
)
from app.knowledge.models import (
    FinancialCategory,
    FreshnessType,
    Jurisdiction,
    KnowledgeManifest,
    KnowledgeValidationReport,
    LoadedKnowledgeDocument,
    ReviewStatus,
    SourceAcquisitionFailure,
)


class KnowledgeCatalog:
    """In-memory catalog backed strictly by local validated knowledge files."""

    def __init__(
        self,
        *,
        manifest: KnowledgeManifest | None,
        documents: list[LoadedKnowledgeDocument],
        validation_report: KnowledgeValidationReport,
    ) -> None:
        self._manifest = manifest
        self._documents: tuple[LoadedKnowledgeDocument, ...] = tuple(documents)
        self._documents_by_id: dict[str, LoadedKnowledgeDocument] = {
            doc.metadata.document_id: doc for doc in documents
        }
        self._validation_report = validation_report

    @classmethod
    def from_directory(
        cls,
        knowledge_dir: Path | None = None,
        *,
        as_of_date: date | None = None,
        strict: bool = False,
    ) -> "KnowledgeCatalog":
        """Build a `KnowledgeCatalog` directly from a local knowledge directory."""
        manifest, loaded_docs, report = load_knowledge_base_from_directory(
            knowledge_dir or DEFAULT_KNOWLEDGE_DATA_DIR,
            as_of_date=as_of_date,
            strict=strict,
        )
        return cls(
            manifest=manifest,
            documents=loaded_docs,
            validation_report=report,
        )

    @property
    def manifest(self) -> KnowledgeManifest | None:
        """Return the validated `KnowledgeManifest` when available."""
        return self._manifest

    @property
    def validation_report(self) -> KnowledgeValidationReport:
        """Return the latest validation audit report produced during loading."""
        return self._validation_report

    @property
    def acquisition_failures(self) -> tuple[SourceAcquisitionFailure, ...]:
        """Return all transparently logged source acquisition failures."""
        return tuple(self._validation_report.acquisition_failures)

    def __len__(self) -> int:
        return len(self._documents)

    def list_document_ids(self) -> list[str]:
        """Return sorted unique IDs of all validly loaded documents."""
        return sorted(self._documents_by_id.keys())

    def list_categories(self) -> list[FinancialCategory]:
        """Return sorted distinct financial categories currently represented in the catalog."""
        present = {doc.metadata.category for doc in self._documents}
        return sorted(present, key=lambda cat: cat.value)

    def get_document(self, document_id: str) -> LoadedKnowledgeDocument | None:
        """Fetch one loaded document by exact `document_id`, or `None` if absent."""
        return self._documents_by_id.get(document_id)

    def get_all_documents(self) -> list[LoadedKnowledgeDocument]:
        """Return all validly loaded documents in manifest order."""
        return list(self._documents)

    def filter_documents(
        self,
        *,
        jurisdiction: Jurisdiction | str | None = None,
        include_jurisdiction_neutral: bool = False,
        category: FinancialCategory | str | None = None,
        review_status: ReviewStatus | str | None = None,
        freshness_type: FreshnessType | str | None = None,
        version: str | None = None,
        applicable_tax_or_financial_year: str | None = None,
        as_of_date: date | None = None,
        only_currently_applicable: bool = False,
        include_expired: bool = True,
    ) -> list[LoadedKnowledgeDocument]:
        """Filter loaded documents cleanly by jurisdiction, freshness, review status, and dates.

        Jurisdiction Safety Rule:
        - Filtering by `jurisdiction=Jurisdiction.INDIA` returns strictly India (`"in"`)
          documents unless `include_jurisdiction_neutral=True` is explicitly requested
          for pairing universal principles with regional rules.
        - Filtering with `only_currently_applicable=True` excludes expired/superseded
          documents AND excludes time-sensitive documents whose effective dates are
          `"unknown"` or outside `as_of_date`.
        """
        target_jurisdiction = (
            Jurisdiction(jurisdiction) if isinstance(jurisdiction, str) else jurisdiction
        )
        target_category = (
            FinancialCategory(category) if isinstance(category, str) else category
        )
        target_review = (
            ReviewStatus(review_status) if isinstance(review_status, str) else review_status
        )
        target_freshness = (
            FreshnessType(freshness_type) if isinstance(freshness_type, str) else freshness_type
        )
        # Use the live current date per call unless an explicit historical/test `as_of_date`
        # was supplied, preventing stale startup dates in long-running server processes (FC-011).
        reference_date = as_of_date or date.today()

        matched: list[LoadedKnowledgeDocument] = []
        for doc in self._documents:
            meta = doc.metadata

            if target_jurisdiction is not None:
                allowed_jurisdictions = {target_jurisdiction}
                if include_jurisdiction_neutral:
                    allowed_jurisdictions.add(Jurisdiction.JURISDICTION_NEUTRAL)
                if meta.jurisdiction not in allowed_jurisdictions:
                    continue

            if target_category is not None and meta.category != target_category:
                continue

            if target_review is not None and meta.review_status != target_review:
                continue

            if target_freshness is not None and meta.freshness_type != target_freshness:
                continue

            if version is not None and meta.version != version.strip():
                continue

            if (
                applicable_tax_or_financial_year is not None
                and meta.applicable_tax_or_financial_year.lower()
                != applicable_tax_or_financial_year.strip().lower()
            ):
                continue

            if not include_expired and meta.is_expired(reference_date):
                continue

            if only_currently_applicable and not meta.is_currently_applicable(reference_date):
                continue

            matched.append(doc)

        return matched

    def get_version_lineage(self, document_id: str) -> list[LoadedKnowledgeDocument]:
        """Follow `supersedes_document_id` links to inspect historical document versions."""
        chain: list[LoadedKnowledgeDocument] = []
        visited: set[str] = set()
        current_id: str | None = document_id

        while current_id is not None and current_id not in visited:
            visited.add(current_id)
            doc = self._documents_by_id.get(current_id)
            if doc is None:
                break
            chain.append(doc)
            current_id = doc.metadata.supersedes_document_id

        return chain
