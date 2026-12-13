"""Standalone curated financial knowledge base package for Finance Copilot (Phase 4.1).

Maintains strict separation from Groq SDK, FastAPI routes, financial calculators,
and frontend components. Provides typed Pydantic metadata models, domain/jurisdiction
policies, local file loading, SHA-256 verification, and auditable catalog filtering.
"""

from app.knowledge.catalog import KnowledgeCatalog
from app.knowledge.loader import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    KnowledgeBaseLoadError,
    load_knowledge_base_from_directory,
)
from app.knowledge.models import (
    APPROVED_SOURCE_DOMAINS,
    AcquisitionFailureReason,
    ContentType,
    FinancialCategory,
    FreshnessType,
    INDIA_ONLY_DOMAINS,
    Jurisdiction,
    KnowledgeDocumentMetadata,
    KnowledgeManifest,
    KnowledgeValidationReport,
    LoadedKnowledgeDocument,
    MAX_DOCUMENT_CONTENT_BYTES,
    MIN_DOCUMENT_CONTENT_CHARS,
    ReviewStatus,
    SourceAcquisitionFailure,
    US_ONLY_DOMAINS,
    ValidationIssue,
    currency_symbol_establishes_jurisdiction,
)
from app.knowledge.validation import (
    compute_content_sha256,
    normalize_content_for_checksum,
    resolve_safe_document_path,
    validate_manifest_and_documents,
)

__all__ = [
    "APPROVED_SOURCE_DOMAINS",
    "AcquisitionFailureReason",
    "ContentType",
    "DEFAULT_KNOWLEDGE_DATA_DIR",
    "FinancialCategory",
    "FreshnessType",
    "INDIA_ONLY_DOMAINS",
    "Jurisdiction",
    "KnowledgeBaseLoadError",
    "KnowledgeCatalog",
    "KnowledgeDocumentMetadata",
    "KnowledgeManifest",
    "KnowledgeValidationReport",
    "LoadedKnowledgeDocument",
    "MAX_DOCUMENT_CONTENT_BYTES",
    "MIN_DOCUMENT_CONTENT_CHARS",
    "ReviewStatus",
    "SourceAcquisitionFailure",
    "US_ONLY_DOMAINS",
    "ValidationIssue",
    "compute_content_sha256",
    "currency_symbol_establishes_jurisdiction",
    "load_knowledge_base_from_directory",
    "normalize_content_for_checksum",
    "resolve_safe_document_path",
    "validate_manifest_and_documents",
]
