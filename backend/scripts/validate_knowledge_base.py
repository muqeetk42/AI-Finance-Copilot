r"""Standalone offline validation & audit CLI for Finance Copilot's knowledge base (Phase 4.1).

Usage:
    backend\.venv\Scripts\python.exe backend\scripts\validate_knowledge_base.py
    backend\.venv\Scripts\python.exe backend\scripts\validate_knowledge_base.py --json
    backend\.venv\Scripts\python.exe backend\scripts\validate_knowledge_base.py --as-of 2026-12-12

Never touches network APIs, never loads `.env` secrets, and prints only sanitized
catalog quality metrics and audit diagnostics.
"""

from __future__ import annotations

import argparse
from datetime import date
import json
from pathlib import Path
import sys

# Ensure UTF-8 terminal output on Windows.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

# Anchor imports cleanly relative to `backend/`.
BACKEND_ROOT_DIRECTORY = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT_DIRECTORY) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT_DIRECTORY))

from app.knowledge.catalog import KnowledgeCatalog  # noqa: E402
from app.knowledge.loader import DEFAULT_KNOWLEDGE_DATA_DIR  # noqa: E402
from app.knowledge.models import KnowledgeValidationReport  # noqa: E402


def _format_distribution(mapping: dict[str, int]) -> list[str]:
    if not mapping:
        return ["  (none)"]
    return [f"  - {key}: {count}" for key, count in mapping.items()]


def render_human_report(report: KnowledgeValidationReport, knowledge_dir: Path) -> str:
    """Format a clear, scannable audit report covering every Phase 4.1 Section 11 metric."""
    errors = [issue for issue in report.issues if issue.severity == "error"]
    warnings = [issue for issue in report.issues if issue.severity == "warning"]

    lines: list[str] = [
        "=== Finance Copilot — Phase 4.1 Knowledge Base Validation Report ===",
        f"Knowledge Directory  : {knowledge_dir}",
        f"As-Of Reference Date : {report.as_of_date.isoformat()}",
        f"Overall Integrity    : {'VALID (0 blocking errors)' if report.is_valid else 'INVALID'}",
        "-" * 70,
        f"Total Documents      : {report.total_documents}",
        f"Valid Documents      : {report.valid_documents}",
        f"Invalid Documents    : {report.invalid_documents}",
        f"Currently Applicable : {report.currently_applicable_documents}",
        f"Expired / Superseded : {report.expired_or_superseded_documents}",
        f"Docs w/ Unknown Dates: {report.documents_with_unknown_dates}",
        f"Duplicate Doc IDs    : {len(report.duplicate_document_ids)}",
        f"Duplicate Content Grp: {len(report.duplicate_content_groups)}",
        f"Acquisition Failures : {report.acquisition_failure_count}",
        f"Total Content Size   : {report.total_size_bytes:,} bytes ({report.total_size_bytes / 1024:.2f} KB)",
        "",
        "Publisher Distribution:",
        *_format_distribution(report.publisher_distribution),
        "",
        "Financial Category Distribution:",
        *_format_distribution(report.category_distribution),
        "",
        "Jurisdiction Distribution:",
        *_format_distribution(report.jurisdiction_distribution),
        "",
        "Freshness Distribution (Evergreen vs. Time-Sensitive):",
        *_format_distribution(report.freshness_distribution),
        "",
        "Review Status Distribution:",
        *_format_distribution(report.review_status_distribution),
    ]

    if report.acquisition_failures:
        lines.append("")
        lines.append("Recorded Source Acquisition Failures (Pending / Deferred):")
        for fail in report.acquisition_failures:
            lines.append(
                f"  - [{fail.reason.value}] {fail.publisher} | {fail.intended_topic} | "
                f"{fail.source_url} ({fail.notes})"
            )

    if errors:
        lines.append("")
        lines.append(f"Blocking Errors ({len(errors)}):")
        for issue in errors:
            lines.append(
                f"  - [{issue.code}] ({issue.document_id or 'manifest'}): {issue.message}"
            )

    if warnings:
        lines.append("")
        lines.append(f"Governance Warnings ({len(warnings)}):")
        # Group repetitive unreviewed warnings concisely while listing distinct notices.
        unreviewed_count = sum(1 for w in warnings if w.code == "unreviewed_document")
        other_warnings = [w for w in warnings if w.code != "unreviewed_document"]
        if unreviewed_count:
            lines.append(
                f"  - [unreviewed_document] {unreviewed_count} document(s) remain in "
                "'pending_human_review' (not yet manually approved)."
            )
        for issue in other_warnings:
            lines.append(
                f"  - [{issue.code}] ({issue.document_id or 'manifest'}): {issue.message}"
            )

    lines.append("-" * 70)
    return "\n".join(lines)


def build_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Validate Finance Copilot's local authoritative financial knowledge base."
    )
    parser.add_argument(
        "--knowledge-dir",
        type=Path,
        default=DEFAULT_KNOWLEDGE_DATA_DIR,
        help="Path to directory containing manifest.json and documents/.",
    )
    parser.add_argument(
        "--as-of",
        type=str,
        default=None,
        help="Optional ISO YYYY-MM-DD date for freshness/expiration checks.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="output_json",
        help="Output the complete validation report as formatted JSON.",
    )
    return parser


def main() -> int:
    args = build_argument_parser().parse_args()
    reference_date = date.fromisoformat(args.as_of) if args.as_of else None

    catalog = KnowledgeCatalog.from_directory(
        args.knowledge_dir,
        as_of_date=reference_date,
        strict=False,
    )
    report = catalog.validation_report

    if args.output_json:
        print(json.dumps(report.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        print(render_human_report(report, args.knowledge_dir))

    return 0 if report.is_valid else 1


if __name__ == "__main__":
    raise SystemExit(main())
