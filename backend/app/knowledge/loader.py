"""Local-only filesystem loader for Finance Copilot's curated knowledge base (Phase 4.1).

Design Principles:
- Reads exclusively from local UTF-8 files under `backend/data/knowledge/` (or an
  explicit test fixture directory) — zero network requests, zero database connections,
  zero LLM or embedding dependencies.
- Delegates all path-traversal containment, SHA-256 verification, duplicate detection,
  and Pydantic schema validation to `app.knowledge.validation`.
- Treats every loaded document body strictly as inert text data.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

from app.knowledge.models import (
    KnowledgeManifest,
    KnowledgeValidationReport,
    LoadedKnowledgeDocument,
)
from app.knowledge.validation import validate_manifest_and_documents

# Default knowledge base paths anchored relative to `backend/app/knowledge/loader.py`.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[2]
DEFAULT_KNOWLEDGE_DATA_DIR = BACKEND_ROOT_DIRECTORY / "data" / "knowledge"
DEFAULT_MANIFEST_FILENAME = "manifest.json"
DEFAULT_DOCUMENTS_SUBDIR = "documents"


class KnowledgeBaseLoadError(Exception):
    """Raised when strict loading fails due to blocking validation errors."""

    def __init__(self, report: KnowledgeValidationReport) -> None:
        error_messages = [
            f"{issue.code} ({issue.document_id or 'manifest'}): {issue.message}"
            for issue in report.issues
            if issue.severity == "error"
        ]
        summary = "; ".join(error_messages[:5]) or "Unknown knowledge base validation failure."
        super().__init__(f"Knowledge base validation failed: {summary}")
        self.report = report


def load_knowledge_base_from_directory(
    knowledge_dir: Path | None = None,
    *,
    as_of_date: date | None = None,
    strict: bool = False,
) -> tuple[KnowledgeManifest | None, list[LoadedKnowledgeDocument], KnowledgeValidationReport]:
    """Load and validate all local knowledge documents from `knowledge_dir`.

    Args:
        knowledge_dir: Directory containing `manifest.json` and `documents/`.
            Defaults to `backend/data/knowledge/`.
        as_of_date: Reference date used for expiration and effective-date checks.
        strict: When True, raises `KnowledgeBaseLoadError` if any blocking error exists.
    """
    active_dir = knowledge_dir or DEFAULT_KNOWLEDGE_DATA_DIR
    manifest_path = active_dir / DEFAULT_MANIFEST_FILENAME
    documents_root = active_dir / DEFAULT_DOCUMENTS_SUBDIR

    manifest, loaded_documents, report = validate_manifest_and_documents(
        manifest_path=manifest_path,
        documents_root=documents_root,
        as_of_date=as_of_date,
    )

    if strict and not report.is_valid:
        raise KnowledgeBaseLoadError(report)

    return manifest, loaded_documents, report
