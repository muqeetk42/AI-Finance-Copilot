"""Standalone curated financial knowledge base and local BM25 retrieval package (Phase 4.1–4.2).

Maintains strict isolation from Groq SDK, FastAPI routes, financial calculators,
embeddings, vector databases, and frontend components.
"""

from app.knowledge.catalog import KnowledgeCatalog
from app.knowledge.chunking import (
    chunk_documents,
    chunk_loaded_document,
    estimate_token_count,
)
from app.knowledge.indexing import LocalBM25Index, compute_catalog_fingerprint
from app.knowledge.loader import (
    DEFAULT_KNOWLEDGE_DATA_DIR,
    KnowledgeBaseLoadError,
    load_knowledge_base_from_directory,
)
from app.knowledge.models import (
    APPROVED_SOURCE_DOMAINS,
    AcquisitionFailureReason,
    ApplicabilityStatus,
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
from app.knowledge.ranking import (
    BM25Config,
    compute_bm25_document_score,
    compute_bm25_idf,
    compute_token_jaccard,
    extract_informative_terms,
    tokenize_for_bm25,
)
from app.knowledge.retrieval import LocalKnowledgeRetriever
from app.knowledge.retrieval_models import (
    ChunkingConfig,
    DocumentChunk,
    IndexResourceMetrics,
    RetrievalFilters,
    RetrievalPolicy,
    RetrievalResult,
    RetrievalStatus,
    RetrievedChunkHit,
    SourceCitation,
    TokenEstimateMethod,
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
    "ApplicabilityStatus",
    "BM25Config",
    "ChunkingConfig",
    "ContentType",
    "DEFAULT_KNOWLEDGE_DATA_DIR",
    "DocumentChunk",
    "FinancialCategory",
    "FreshnessType",
    "INDIA_ONLY_DOMAINS",
    "IndexResourceMetrics",
    "Jurisdiction",
    "KnowledgeBaseLoadError",
    "KnowledgeCatalog",
    "KnowledgeDocumentMetadata",
    "KnowledgeManifest",
    "KnowledgeValidationReport",
    "LoadedKnowledgeDocument",
    "LocalBM25Index",
    "LocalKnowledgeRetriever",
    "MAX_DOCUMENT_CONTENT_BYTES",
    "MIN_DOCUMENT_CONTENT_CHARS",
    "RetrievalFilters",
    "RetrievalPolicy",
    "RetrievalResult",
    "RetrievalStatus",
    "RetrievedChunkHit",
    "ReviewStatus",
    "SourceAcquisitionFailure",
    "SourceCitation",
    "TokenEstimateMethod",
    "US_ONLY_DOMAINS",
    "ValidationIssue",
    "chunk_documents",
    "chunk_loaded_document",
    "compute_bm25_document_score",
    "compute_bm25_idf",
    "compute_catalog_fingerprint",
    "compute_content_sha256",
    "compute_token_jaccard",
    "currency_symbol_establishes_jurisdiction",
    "estimate_token_count",
    "extract_informative_terms",
    "load_knowledge_base_from_directory",
    "normalize_content_for_checksum",
    "resolve_safe_document_path",
    "tokenize_for_bm25",
    "validate_manifest_and_documents",
]
