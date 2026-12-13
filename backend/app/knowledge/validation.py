"""Path containment, SHA-256 integrity, and quality validation for the knowledge base (Phase 4.1).

Performs strictly offline local validation — zero network calls, zero LLM calls,
zero code execution of untrusted document text.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date
import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.knowledge.models import (
    KnowledgeDocumentMetadata,
    KnowledgeManifest,
    KnowledgeValidationReport,
    LoadedKnowledgeDocument,
    MAX_DOCUMENT_CONTENT_BYTES,
    MIN_DOCUMENT_CONTENT_CHARS,
    ReviewStatus,
    SourceAcquisitionFailure,
    ValidationIssue,
)


def normalize_content_for_checksum(raw_text: str) -> str:
    """Normalize line endings to canonical LF so checksums match across Windows and POSIX."""
    return raw_text.replace("\r\n", "\n").replace("\r", "\n")


def compute_content_sha256(raw_text: str) -> str:
    """Compute a deterministic lowercase SHA-256 hex digest over canonical UTF-8 LF text."""
    canonical_text = normalize_content_for_checksum(raw_text)
    return hashlib.sha256(canonical_text.encode("utf-8")).hexdigest()


def resolve_safe_document_path(documents_root: Path, relative_file_path: str) -> Path:
    """Resolve `relative_file_path` strictly inside `documents_root`, blocking traversal.

    Rejects:
    - Backslashes or Windows drive prefixes (`C:...`),
    - Leading slashes (`/etc/passwd`),
    - Parent-directory segments (`..`),
    - Symlinks or resolved paths escaping `documents_root`.
    """
    cleaned = relative_file_path.strip()
    if not cleaned:
        raise ValueError("Document path cannot be empty.")
    if "\\" in cleaned or cleaned.startswith("/") or (len(cleaned) >= 2 and cleaned[1] == ":"):
        raise ValueError(f"Unsafe or absolute document path rejected: '{relative_file_path}'.")

    path_parts = cleaned.split("/")
    if any(part in ("", ".", "..") for part in path_parts):
        raise ValueError(f"Path traversal segment rejected: '{relative_file_path}'.")

    resolved_root = documents_root.resolve()
    candidate_path = (resolved_root / Path(*path_parts)).resolve()

    try:
        candidate_path.relative_to(resolved_root)
    except ValueError:
        raise ValueError(
            f"Resolved path escapes knowledge documents directory: '{relative_file_path}'."
        ) from None

    return candidate_path


def validate_manifest_and_documents(
    *,
    manifest_path: Path,
    documents_root: Path,
    as_of_date: date | None = None,
) -> tuple[KnowledgeManifest | None, list[LoadedKnowledgeDocument], KnowledgeValidationReport]:
    """Load and audit the local knowledge manifest and every referenced document file.

    Detects:
    - Missing or malformed `manifest.json`,
    - Per-document Pydantic schema errors (unapproved domains, missing metadata, bad dates),
    - Duplicate `document_id`s,
    - Path traversal attempts,
    - Missing document files,
    - Empty / undersized / oversized document bodies,
    - SHA-256 checksum mismatches,
    - Duplicate normalized content across distinct document IDs,
    - Expired or superseded regulatory documents,
    - Unresolved `supersedes_document_id` references or documented source disagreements.
    """
    effective_as_of = as_of_date or date.today()
    issues: list[ValidationIssue] = []
    loaded_documents: list[LoadedKnowledgeDocument] = []
    acquisition_failures: list[SourceAcquisitionFailure] = []

    if not manifest_path.exists():
        issues.append(
            ValidationIssue(
                severity="error",
                code="manifest_missing",
                message=f"Knowledge manifest not found at '{manifest_path}'.",
            )
        )
        return None, [], _build_empty_invalid_report(effective_as_of, issues)

    try:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as parse_err:
        issues.append(
            ValidationIssue(
                severity="error",
                code="manifest_malformed_json",
                message=f"Could not parse manifest JSON: {type(parse_err).__name__}: {parse_err}",
            )
        )
        return None, [], _build_empty_invalid_report(effective_as_of, issues)

    if not isinstance(raw_manifest, dict):
        issues.append(
            ValidationIssue(
                severity="error",
                code="manifest_invalid_root",
                message="Knowledge manifest root must be a JSON object.",
            )
        )
        return None, [], _build_empty_invalid_report(effective_as_of, issues)

    # Validate acquisition_failures independently so valid entries still appear in reports.
    raw_failures = raw_manifest.get("acquisition_failures", [])
    if isinstance(raw_failures, list):
        for idx, raw_failure in enumerate(raw_failures):
            try:
                acquisition_failures.append(SourceAcquisitionFailure.model_validate(raw_failure))
            except ValidationError as fail_err:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="invalid_acquisition_failure_entry",
                        message=f"acquisition_failures[{idx}] invalid: {fail_err.errors()[0]['msg']}",
                    )
                )
    else:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_acquisition_failures_type",
                message="'acquisition_failures' must be a list.",
            )
        )

    raw_docs = raw_manifest.get("documents")
    if not isinstance(raw_docs, list):
        issues.append(
            ValidationIssue(
                severity="error",
                code="manifest_missing_documents_list",
                message="Manifest must contain a 'documents' list.",
            )
        )
        return None, [], _build_empty_invalid_report(effective_as_of, issues)

    # Validate each document entry individually so one bad record does not hide other diagnostics.
    valid_metadata_records: list[KnowledgeDocumentMetadata] = []
    seen_document_ids: Counter[str] = Counter()
    invalid_document_count = 0

    for idx, raw_doc in enumerate(raw_docs):
        raw_doc_id = (
            str(raw_doc.get("document_id"))
            if isinstance(raw_doc, dict) and raw_doc.get("document_id") is not None
            else f"index_{idx}"
        )

        # Explicitly catch unsafe relative paths BEFORE Pydantic validation too for clear diagnostics.
        if isinstance(raw_doc, dict) and isinstance(raw_doc.get("relative_file_path"), str):
            try:
                resolve_safe_document_path(documents_root, raw_doc["relative_file_path"])
            except ValueError as path_err:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="path_traversal_rejected",
                        document_id=raw_doc_id,
                        message=str(path_err),
                    )
                )
                invalid_document_count += 1
                continue

        try:
            doc_meta = KnowledgeDocumentMetadata.model_validate(raw_doc)
        except ValidationError as meta_err:
            first_err = meta_err.errors()[0]
            loc = ".".join(str(part) for part in first_err.get("loc", ()))
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_metadata",
                    document_id=raw_doc_id,
                    message=f"Field '{loc}': {first_err.get('msg', 'validation failed')}",
                )
            )
            invalid_document_count += 1
            continue

        seen_document_ids[doc_meta.document_id] += 1
        valid_metadata_records.append(doc_meta)

    # Flag duplicate document IDs explicitly.
    duplicate_document_ids = sorted(
        doc_id for doc_id, count in seen_document_ids.items() if count > 1
    )
    for dup_id in duplicate_document_ids:
        issues.append(
            ValidationIssue(
                severity="error",
                code="duplicate_document_id",
                document_id=dup_id,
                message=f"Duplicate document_id '{dup_id}' appears {seen_document_ids[dup_id]} times.",
            )
        )

    # Validate referenced document files, sizes, checksums, and duplicate body content.
    content_hash_to_ids: dict[str, list[str]] = defaultdict(list)
    total_size_bytes = 0
    per_doc_has_file_error: set[str] = set()

    for doc_meta in valid_metadata_records:
        try:
            resolved_path = resolve_safe_document_path(documents_root, doc_meta.relative_file_path)
        except ValueError as path_err:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="path_traversal_rejected",
                    document_id=doc_meta.document_id,
                    message=str(path_err),
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        if not resolved_path.exists() or not resolved_path.is_file():
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="missing_document_file",
                    document_id=doc_meta.document_id,
                    message=f"Document file not found: '{doc_meta.relative_file_path}'.",
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        raw_bytes = resolved_path.read_bytes()
        size_bytes = len(raw_bytes)
        if size_bytes > MAX_DOCUMENT_CONTENT_BYTES:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="document_too_large",
                    document_id=doc_meta.document_id,
                    message=(
                        f"Document size ({size_bytes} bytes) exceeds maximum limit "
                        f"of {MAX_DOCUMENT_CONTENT_BYTES} bytes."
                    ),
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        try:
            text_content = raw_bytes.decode("utf-8")
        except UnicodeDecodeError:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="invalid_utf8_encoding",
                    document_id=doc_meta.document_id,
                    message="Document file is not valid UTF-8 text.",
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        stripped_text = text_content.strip()
        if not stripped_text:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="empty_document_content",
                    document_id=doc_meta.document_id,
                    message="Document file content is empty or whitespace-only.",
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        if len(stripped_text) < MIN_DOCUMENT_CONTENT_CHARS:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="document_too_short",
                    document_id=doc_meta.document_id,
                    message=(
                        f"Document content ({len(stripped_text)} chars) is below minimum "
                        f"substantive length ({MIN_DOCUMENT_CONTENT_CHARS} chars)."
                    ),
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        computed_sha256 = compute_content_sha256(text_content)
        if computed_sha256 != doc_meta.content_checksum_sha256:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="checksum_mismatch",
                    document_id=doc_meta.document_id,
                    message=(
                        f"SHA-256 mismatch: manifest expects '{doc_meta.content_checksum_sha256}', "
                        f"file computes '{computed_sha256}'."
                    ),
                )
            )
            per_doc_has_file_error.add(doc_meta.document_id)
            continue

        total_size_bytes += size_bytes
        content_hash_to_ids[computed_sha256].append(doc_meta.document_id)
        loaded_documents.append(
            LoadedKnowledgeDocument(
                metadata=doc_meta,
                content=normalize_content_for_checksum(text_content),
                size_bytes=size_bytes,
                computed_checksum_sha256=computed_sha256,
            )
        )

        # Informational warnings for governance visibility (not fatal structural errors).
        if doc_meta.is_expired(effective_as_of):
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="expired_or_superseded_document",
                    document_id=doc_meta.document_id,
                    message="Document is expired or superseded and must not be treated as currently applicable.",
                )
            )
        if doc_meta.review_status == ReviewStatus.PENDING_HUMAN_REVIEW:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="unreviewed_document",
                    document_id=doc_meta.document_id,
                    message="Document is pending human review and has not been manually approved.",
                )
            )
        if doc_meta.source_disagreement_note:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="source_disagreement_preserved",
                    document_id=doc_meta.document_id,
                    message=f"Authoritative source disagreement flagged for human review: {doc_meta.source_disagreement_note}",
                )
            )
        for review_flag in doc_meta.metadata_review_flags:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="metadata_review_flagged",
                    document_id=doc_meta.document_id,
                    message=review_flag,
                )
            )

    # Detect duplicate content across distinct document IDs.
    duplicate_content_groups = [
        sorted(set(doc_ids))
        for doc_ids in content_hash_to_ids.values()
        if len(set(doc_ids)) > 1
    ]
    for group in duplicate_content_groups:
        issues.append(
            ValidationIssue(
                severity="error",
                code="duplicate_document_content",
                document_id=group[0],
                message=f"Identical document content shared across multiple IDs: {group}.",
            )
        )

    # Check that `supersedes_document_id` references a known historical document ID.
    known_ids = {meta.document_id for meta in valid_metadata_records}
    for doc_meta in valid_metadata_records:
        if (
            doc_meta.supersedes_document_id is not None
            and doc_meta.supersedes_document_id not in known_ids
        ):
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="unknown_superseded_document_id",
                    document_id=doc_meta.document_id,
                    message=(
                        f"supersedes_document_id '{doc_meta.supersedes_document_id}' "
                        "is not present in the local manifest."
                    ),
                )
            )

    # Build top-level manifest object if header fields validate cleanly.
    validated_manifest: KnowledgeManifest | None = None
    try:
        validated_manifest = KnowledgeManifest(
            manifest_version=str(raw_manifest.get("manifest_version", "1.0.0")),
            updated_date=raw_manifest["updated_date"],
            jurisdiction_policy_note=str(
                raw_manifest.get(
                    "jurisdiction_policy_note",
                    "India-specific rules remain 'in', U.S.-specific rules remain 'us', and currency symbols never establish jurisdiction.",
                )
            ),
            documents=valid_metadata_records,
            acquisition_failures=acquisition_failures,
        )
    except (KeyError, ValidationError) as header_err:
        issues.append(
            ValidationIssue(
                severity="error",
                code="invalid_manifest_header",
                message=f"Manifest header validation failed: {header_err}",
            )
        )

    # Compute summary distributions across valid loaded documents.
    publisher_dist = dict(sorted(Counter(d.metadata.publisher for d in loaded_documents).items()))
    category_dist = dict(sorted(Counter(d.metadata.category.value for d in loaded_documents).items()))
    jurisdiction_dist = dict(
        sorted(Counter(d.metadata.jurisdiction.value for d in loaded_documents).items())
    )
    freshness_dist = dict(
        sorted(Counter(d.metadata.freshness_type.value for d in loaded_documents).items())
    )
    review_dist = dict(
        sorted(Counter(d.metadata.review_status.value for d in loaded_documents).items())
    )

    total_invalid = invalid_document_count + len(per_doc_has_file_error)
    has_blocking_errors = any(issue.severity == "error" for issue in issues)

    report = KnowledgeValidationReport(
        is_valid=not has_blocking_errors,
        as_of_date=effective_as_of,
        total_documents=len(raw_docs),
        valid_documents=len(loaded_documents),
        invalid_documents=total_invalid,
        total_size_bytes=total_size_bytes,
        publisher_distribution=publisher_dist,
        category_distribution=category_dist,
        jurisdiction_distribution=jurisdiction_dist,
        freshness_distribution=freshness_dist,
        review_status_distribution=review_dist,
        documents_with_unknown_dates=sum(
            1 for d in loaded_documents if d.metadata.has_unknown_dates()
        ),
        currently_applicable_documents=sum(
            1 for d in loaded_documents if d.metadata.is_currently_applicable(effective_as_of)
        ),
        expired_or_superseded_documents=sum(
            1 for d in loaded_documents if d.metadata.is_expired(effective_as_of)
        ),
        duplicate_document_ids=duplicate_document_ids,
        duplicate_content_groups=duplicate_content_groups,
        acquisition_failure_count=len(acquisition_failures),
        acquisition_failures=acquisition_failures,
        issues=issues,
    )

    return validated_manifest, loaded_documents, report


def _build_empty_invalid_report(
    as_of_date: date,
    issues: list[ValidationIssue],
) -> KnowledgeValidationReport:
    """Create a zero-document invalid report when the manifest itself cannot be read."""
    return KnowledgeValidationReport(
        is_valid=False,
        as_of_date=as_of_date,
        total_documents=0,
        valid_documents=0,
        invalid_documents=0,
        total_size_bytes=0,
        publisher_distribution={},
        category_distribution={},
        jurisdiction_distribution={},
        freshness_distribution={},
        review_status_distribution={},
        documents_with_unknown_dates=0,
        currently_applicable_documents=0,
        expired_or_superseded_documents=0,
        duplicate_document_ids=[],
        duplicate_content_groups=[],
        acquisition_failure_count=0,
        acquisition_failures=[],
        issues=issues,
    )
