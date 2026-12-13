"""Deterministic heading-aware Markdown document chunker for Finance Copilot (Phase 4.2).

Algorithm & Design Principles:
1. Parses each validated UTF-8 Markdown document line-by-line, tracking exact 1-based
   line ranges (`start_line`, `end_line`) and maintaining a nested heading stack
   (`#`, `##`, `###`, `####`) so every chunk retains its exact `heading` and full
   `section_path`.
2. Groups each section into atomic content blocks:
   - Keeps an introductory paragraph immediately preceding a bulleted/numbered list
     bound together with that list whenever their combined size fits `target_max_tokens`
     so list definitions are never severed from their items.
3. Targets approximately `250–400` estimated tokens per chunk (`hard_max_tokens = 450`):
   - Sections fitting within `target_max_tokens` remain intact as single coherent chunks.
   - Oversized sections split cleanly at atomic block boundaries with configurable
     `overlap_tokens` (default `40`) and prepend the section breadcrumb heading when
     continuing a split section.
   - Single oversized paragraphs (> `hard_max_tokens`) fall back cleanly to sentence-
     boundary splitting so `hard_max_tokens` is strictly respected.
4. Generates stable deterministic chunk IDs (`<doc_id>::v<ver>::c<idx>::<hash8>`),
   deduplicates identical normalized chunk text across the corpus, and enforces a
   hard `max_chunks_per_document` ceiling.
5. Clearly labels all token counts as `HEURISTIC_WORD_CHAR_APPROXIMATION` (never
   confused with an exact model BPE tokenizer).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
import math
import re

from app.knowledge.models import LoadedKnowledgeDocument
from app.knowledge.retrieval_models import (
    ChunkingConfig,
    DocumentChunk,
    TokenEstimateMethod,
)
from app.knowledge.validation import compute_content_sha256, normalize_content_for_checksum

# Markdown heading regex (`#` through `####`).
HEADING_LINE_PATTERN = re.compile(r"^(#{1,4})\s+(.+?)\s*#*\s*$")

# Bullet or numbered list item line detector.
LIST_ITEM_PATTERN = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")

# Conservative sentence splitter for oversized single paragraphs.
SENTENCE_SPLIT_PATTERN = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(₹$€£])")

# Standard navigation / external-link directory section titles (case-insensitive exact match).
NAVIGATION_DIRECTORY_HEADINGS: frozenset[str] = frozenset(
    {
        "additional information",
        "related links",
        "related resources",
        "further reading",
        "external links",
        "see also",
    }
)

# Detects short bulletin / brochure / quiz / website promo-card pointer lines lacking substantive definitions.
DIRECTORY_POINTER_PATTERN = re.compile(
    r"(?:investor\s+bulletin|pdf\s+brochure|read\s+this\s+pdf|investing\s+quiz|"
    r"how\s+to\s+read\s+a\s+|test\s+your\s+knowledge|for\s+more\s+information\s*,?\s*see|"
    r"^learn\s+(?:why|how|more\s+about)\b)",
    re.IGNORECASE,
)


def _normalize_heading_key(text: str) -> str:
    """Normalize a heading or jump-link line for exact in-page TOC comparison."""
    return re.sub(r"\s+", " ", text.strip().rstrip(":")).lower()


def _is_in_page_toc_fragment(
    section: _ParsedSection,
    later_heading_keys: set[str],
) -> bool:
    """Return True when a section is strictly an in-page table-of-contents jump-link stub.

    Never discards short declarative financial definitions or warnings (such as
    `Note: Net short-term capital gains are subject to taxation...`): requires EVERY
    non-empty line in the section to match a subsequent heading in the same document
    and contain zero declarative sentences ending in a period.
    """
    non_empty_lines = [
        line.strip()
        for blk in section.blocks
        for line in blk.text.split("\n")
        if line.strip()
    ]
    if not non_empty_lines:
        return True
    # Any declarative sentence ending with a period is substantive content, never a TOC stub.
    if any(line.endswith(".") for line in non_empty_lines):
        return False
    return all(_normalize_heading_key(line) in later_heading_keys for line in non_empty_lines)


def _is_navigation_or_link_directory_section(section: _ParsedSection) -> bool:
    """Return True when a section is an external link-directory, quiz card, or brochure teaser block.

    Preserves all substantive definitions, rules, qualifications, and warnings:
    - Case 1: Section sits under a navigation heading (`Additional Information`, `Related Links`, etc.)
      and >= 50% of its blocks are bulletin/brochure/quiz pointers or bare link titles.
    - Case 2: Section is a standalone website promo/quiz/brochure teaser card where EVERY block
      is a short call-to-action pointer (`<= 35` words matching `DIRECTORY_POINTER_PATTERN`, e.g.,
      `"Test your knowledge..."`, `"Read this PDF brochure..."`, `"Learn why ..."`).
    """
    if not section.blocks:
        return True

    has_nav_heading = any(
        _normalize_heading_key(part) in NAVIGATION_DIRECTORY_HEADINGS
        for part in section.section_path
    )

    directory_like_blocks = 0
    strict_cta_pointer_blocks = 0
    for blk in section.blocks:
        text = blk.text.strip()
        word_count = len(text.split())
        matches_pointer = bool(DIRECTORY_POINTER_PATTERN.search(text))
        if matches_pointer:
            directory_like_blocks += 1
            if word_count <= 35:
                strict_cta_pointer_blocks += 1
        elif word_count <= 20 and not text.endswith("."):
            # Bare title-case link label without a sentence period.
            directory_like_blocks += 1

    if has_nav_heading and (directory_like_blocks / len(section.blocks)) >= 0.50:
        return True

    # Standalone website promo card / quiz teaser (1-2 short CTA blocks, zero explanatory prose).
    if len(section.blocks) <= 2 and strict_cta_pointer_blocks == len(section.blocks):
        return True

    return False


def _filter_non_substantive_sections(
    sections: Sequence[_ParsedSection],
) -> list[_ParsedSection]:
    """Exclude pure in-page TOC stubs and navigation/link-directory sections before coalescing."""
    filtered: list[_ParsedSection] = []
    for idx, section in enumerate(sections):
        later_heading_keys = {
            _normalize_heading_key(part)
            for later in sections[idx + 1 :]
            for part in later.section_path
        }
        if _is_in_page_toc_fragment(section, later_heading_keys):
            continue
        if _is_navigation_or_link_directory_section(section):
            continue
        filtered.append(section)
    return filtered


def estimate_token_count(text: str) -> int:
    """Return a conservative heuristic token approximation (NOT an exact BPE tokenizer).

    Uses `max(round(word_count * 1.33), ceil(char_count / 4))` so estimated context
    budgets slightly over-estimate real BPE tokens rather than risking unexpected
    Groq free-tier TPM overflows.
    """
    cleaned = text.strip()
    if not cleaned:
        return 0
    word_count = len(cleaned.split())
    char_count = len(cleaned)
    word_based = int(round(word_count * 1.33))
    char_based = math.ceil(char_count / 4.0)
    return max(1, word_based, char_based)


@dataclass(frozen=True)
class _RawBlock:
    """Single contiguous Markdown paragraph, blockquote, or list block with 1-based lines."""

    text: str
    start_line: int
    end_line: int
    is_list: bool


@dataclass(frozen=True)
class _ParsedSection:
    """Single Markdown heading section paired with its nested heading path and atomic blocks."""

    heading: str
    section_path: tuple[str, ...]
    heading_line: int
    blocks: tuple[_RawBlock, ...]


def _parse_markdown_into_sections(
    content: str,
    fallback_title: str,
) -> list[_ParsedSection]:
    """Parse normalized Markdown into ordered sections preserving exact 1-based line numbers."""
    normalized = normalize_content_for_checksum(content)
    lines = normalized.split("\n")

    # Stack of `(level, heading_text)` maintaining full hierarchical `section_path`.
    heading_stack: list[tuple[int, str]] = []
    current_heading = fallback_title
    current_path: tuple[str, ...] = (fallback_title,)
    current_heading_line = 1
    section_line_buffers: list[tuple[int, str]] = []

    sections: list[_ParsedSection] = []

    def _flush_section() -> None:
        blocks = _group_section_lines_into_blocks(section_line_buffers)
        if blocks:
            sections.append(
                _ParsedSection(
                    heading=current_heading,
                    section_path=current_path,
                    heading_line=current_heading_line,
                    blocks=tuple(blocks),
                )
            )
        section_line_buffers.clear()

    for line_no, raw_line in enumerate(lines, start=1):
        heading_match = HEADING_LINE_PATTERN.match(raw_line.strip())
        if heading_match:
            _flush_section()
            level = len(heading_match.group(1))
            heading_text = heading_match.group(2).strip()
            # Pop any deeper or equal-level headings from the hierarchy stack.
            while heading_stack and heading_stack[-1][0] >= level:
                heading_stack.pop()
            heading_stack.append((level, heading_text))
            current_heading = heading_text
            current_path = tuple(title for _, title in heading_stack)
            current_heading_line = line_no
        else:
            section_line_buffers.append((line_no, raw_line))

    _flush_section()
    return sections


def _estimate_section_tokens(section: _ParsedSection) -> int:
    """Estimate combined token count of a parsed section including its heading breadcrumb."""
    header = f"## {' > '.join(section.section_path)}"
    body = "\n\n".join(b.text for b in section.blocks)
    return estimate_token_count(f"{header}\n\n{body}")


def _coalesce_short_sections(
    sections: Sequence[_ParsedSection],
    config: ChunkingConfig,
) -> list[_ParsedSection]:
    """Combine consecutive short sections in the same document toward `target_min_tokens..target_max_tokens`.

    Prevents tiny 20-60 token intro/attribution slivers or brief sibling subsections from
    becoming fragmented low-context chunks while preserving full section headings and
    exact 1-based line ranges.
    """
    if len(sections) <= 1:
        return list(sections)

    coalesced: list[_ParsedSection] = []
    idx = 0
    while idx < len(sections):
        current = sections[idx]
        cur_tokens = _estimate_section_tokens(current)

        # Merge subsequent short sections while current is below target_min_tokens and
        # the combined section stays cleanly within target_max_tokens.
        while idx + 1 < len(sections) and cur_tokens < config.target_min_tokens:
            nxt = sections[idx + 1]
            # Prefix next section's sub-heading explicitly inside its first block for full traceability.
            nxt_heading_label = nxt.heading
            first_nxt_block = nxt.blocks[0]
            tagged_first = _RawBlock(
                text=f"### {nxt_heading_label}\n\n{first_nxt_block.text}",
                start_line=min(nxt.heading_line, first_nxt_block.start_line),
                end_line=first_nxt_block.end_line,
                is_list=first_nxt_block.is_list,
            )
            merged_blocks = current.blocks + (tagged_first,) + nxt.blocks[1:]
            # Preserve unique hierarchical headings in `section_path`.
            merged_path = list(current.section_path)
            for part in nxt.section_path:
                if part not in merged_path:
                    merged_path.append(part)
            candidate = _ParsedSection(
                heading=current.heading if cur_tokens >= 90 else nxt.heading,
                section_path=tuple(merged_path),
                heading_line=current.heading_line,
                blocks=merged_blocks,
            )
            cand_tokens = _estimate_section_tokens(candidate)
            if cand_tokens <= config.target_max_tokens:
                current = candidate
                cur_tokens = cand_tokens
                idx += 1
            else:
                break

        coalesced.append(current)
        idx += 1

    return coalesced


def _group_section_lines_into_blocks(
    numbered_lines: Sequence[tuple[int, str]],
) -> list[_RawBlock]:
    """Group non-blank lines into paragraph or list blocks without losing line boundaries."""
    raw_blocks: list[_RawBlock] = []
    buf_lines: list[str] = []
    buf_start: int | None = None
    buf_end: int = 1
    buf_is_list = False

    def _emit_block() -> None:
        nonlocal buf_start, buf_is_list
        if buf_lines and buf_start is not None:
            joined = "\n".join(buf_lines).strip()
            if joined:
                raw_blocks.append(
                    _RawBlock(
                        text=joined,
                        start_line=buf_start,
                        end_line=buf_end,
                        is_list=buf_is_list,
                    )
                )
        buf_lines.clear()
        buf_start = None
        buf_is_list = False

    for line_no, raw_line in numbered_lines:
        stripped = raw_line.strip()
        if not stripped:
            _emit_block()
            continue

        line_is_list = bool(LIST_ITEM_PATTERN.match(raw_line))
        if buf_start is None:
            buf_start = line_no
            buf_end = line_no
            buf_is_list = line_is_list
            buf_lines.append(stripped)
        elif line_is_list != buf_is_list:
            # Start a fresh block when transitioning between prose paragraph and list items.
            _emit_block()
            buf_start = line_no
            buf_end = line_no
            buf_is_list = line_is_list
            buf_lines.append(stripped)
        else:
            buf_end = line_no
            buf_lines.append(stripped)

    _emit_block()
    return raw_blocks


def _bind_lead_in_paragraphs_with_lists(
    blocks: Sequence[_RawBlock],
    max_tokens: int,
) -> list[_RawBlock]:
    """Keep a short introductory paragraph attached to its immediately following list."""
    merged: list[_RawBlock] = []
    idx = 0
    while idx < len(blocks):
        current = blocks[idx]
        if (
            not current.is_list
            and idx + 1 < len(blocks)
            and blocks[idx + 1].is_list
            and (current.text.endswith(":") or estimate_token_count(current.text) <= 90)
        ):
            combined_text = f"{current.text}\n\n{blocks[idx + 1].text}"
            if estimate_token_count(combined_text) <= max_tokens:
                merged.append(
                    _RawBlock(
                        text=combined_text,
                        start_line=current.start_line,
                        end_line=blocks[idx + 1].end_line,
                        is_list=True,
                    )
                )
                idx += 2
                continue
        merged.append(current)
        idx += 1
    return merged


def _split_oversized_block_by_sentences(
    block: _RawBlock,
    *,
    hard_max_tokens: int,
    overlap_tokens: int,
) -> list[_RawBlock]:
    """Split a single paragraph or list exceeding `hard_max_tokens` cleanly."""
    if estimate_token_count(block.text) <= hard_max_tokens:
        return [block]

    # Prefer line splitting for long lists; sentence splitting for dense prose paragraphs.
    units = (
        [line.strip() for line in block.text.split("\n") if line.strip()]
        if block.is_list
        else [s.strip() for s in SENTENCE_SPLIT_PATTERN.split(block.text) if s.strip()]
    )

    # Fallback to fixed word slices only if a single unbroken sentence still exceeds hard_max_tokens.
    safe_units: list[str] = []
    max_words_per_slice = max(40, int(hard_max_tokens / 1.45))
    for unit in units:
        if estimate_token_count(unit) <= hard_max_tokens:
            safe_units.append(unit)
        else:
            words = unit.split()
            for start in range(0, len(words), max_words_per_slice):
                safe_units.append(" ".join(words[start : start + max_words_per_slice]))

    joiner = "\n" if block.is_list else " "
    sub_blocks: list[_RawBlock] = []
    current_units: list[str] = []

    for unit in safe_units:
        candidate = joiner.join(current_units + [unit])
        if current_units and estimate_token_count(candidate) > hard_max_tokens:
            sub_blocks.append(
                _RawBlock(
                    text=joiner.join(current_units),
                    start_line=block.start_line,
                    end_line=block.end_line,
                    is_list=block.is_list,
                )
            )
            # Carry a bounded trailing overlap when starting the next slice.
            overlap_slice: list[str] = []
            if overlap_tokens > 0:
                for prev_unit in reversed(current_units):
                    trial = joiner.join([prev_unit] + overlap_slice)
                    if estimate_token_count(trial) <= overlap_tokens:
                        overlap_slice.insert(0, prev_unit)
                    else:
                        break
            current_units = overlap_slice + [unit]
        else:
            current_units.append(unit)

    if current_units:
        sub_blocks.append(
            _RawBlock(
                text=joiner.join(current_units),
                start_line=block.start_line,
                end_line=block.end_line,
                is_list=block.is_list,
            )
        )

    return sub_blocks


def _build_section_chunks(
    section: _ParsedSection,
    config: ChunkingConfig,
) -> list[tuple[str, int, int]]:
    """Convert one parsed section into `(chunk_text, start_line, end_line)` tuples."""
    header_prefix = " > ".join(section.section_path)
    header_line_text = f"## {header_prefix}"
    header_overhead = estimate_token_count(header_line_text) + 2

    effective_max = max(80, config.target_max_tokens - header_overhead)
    effective_hard_max = max(effective_max, config.hard_max_tokens - header_overhead)

    bound_blocks = _bind_lead_in_paragraphs_with_lists(section.blocks, max_tokens=effective_max)

    # Prevent short introductory paragraphs (< 65 est. tokens) from being stranded as tiny
    # standalone chunks right before an oversized block by joining them prior to sentence splitting.
    smoothed_blocks: list[_RawBlock] = []
    blk_idx = 0
    while blk_idx < len(bound_blocks):
        cur_blk = bound_blocks[blk_idx]
        if (
            blk_idx + 1 < len(bound_blocks)
            and estimate_token_count(cur_blk.text) < 65
            and estimate_token_count(bound_blocks[blk_idx + 1].text) > effective_max
        ):
            nxt_blk = bound_blocks[blk_idx + 1]
            smoothed_blocks.append(
                _RawBlock(
                    text=f"{cur_blk.text}\n\n{nxt_blk.text}",
                    start_line=cur_blk.start_line,
                    end_line=nxt_blk.end_line,
                    is_list=nxt_blk.is_list,
                )
            )
            blk_idx += 2
            continue
        smoothed_blocks.append(cur_blk)
        blk_idx += 1

    atomic_blocks: list[_RawBlock] = []
    for block in smoothed_blocks:
        atomic_blocks.extend(
            _split_oversized_block_by_sentences(
                block,
                hard_max_tokens=effective_hard_max,
                overlap_tokens=config.overlap_tokens,
            )
        )

    chunks_raw: list[tuple[str, int, int]] = []
    acc_blocks: list[_RawBlock] = []

    def _emit_accumulated() -> None:
        if not acc_blocks:
            return
        body = "\n\n".join(b.text for b in acc_blocks).strip()
        full_text = f"{header_line_text}\n\n{body}"
        start_ln = min(section.heading_line, acc_blocks[0].start_line) if not chunks_raw else acc_blocks[0].start_line
        end_ln = acc_blocks[-1].end_line
        chunks_raw.append((full_text, start_ln, end_ln))

    for block in atomic_blocks:
        trial_body = "\n\n".join(b.text for b in acc_blocks + [block])
        trial_full = f"{header_line_text}\n\n{trial_body}"
        if acc_blocks and estimate_token_count(trial_full) > config.target_max_tokens:
            _emit_accumulated()
            # Carry trailing block overlap if it fits within `overlap_tokens` and leaves room.
            overlap_blocks: list[_RawBlock] = []
            if config.overlap_tokens > 0:
                last_blk = acc_blocks[-1]
                if (
                    estimate_token_count(last_blk.text) <= config.overlap_tokens
                    and estimate_token_count(f"{header_line_text}\n\n{last_blk.text}\n\n{block.text}")
                    <= config.hard_max_tokens
                ):
                    overlap_blocks = [last_blk]
            acc_blocks = overlap_blocks + [block]
        else:
            acc_blocks.append(block)

    _emit_accumulated()

    # Coalesce a tiny trailing fragment (< 60 est. tokens, e.g., an important closing Note)
    # onto the previous chunk of the SAME section whenever combined size fits `hard_max_tokens`,
    # preserving every word of the qualification plus its exact end_line provenance.
    if len(chunks_raw) >= 2:
        prev_text, prev_start, _ = chunks_raw[-2]
        last_text, _, last_end = chunks_raw[-1]
        if estimate_token_count(last_text) < 60:
            # Strip duplicate header prefix from trailing fragment before joining.
            last_body = (
                last_text[len(header_line_text) :].strip()
                if last_text.startswith(header_line_text)
                else last_text
            )
            merged_tail = f"{prev_text}\n\n{last_body}"
            if estimate_token_count(merged_tail) <= config.hard_max_tokens:
                chunks_raw[-2] = (merged_tail, prev_start, last_end)
                chunks_raw.pop()

    return chunks_raw


def chunk_loaded_document(
    document: LoadedKnowledgeDocument,
    *,
    config: ChunkingConfig | None = None,
    seen_chunk_hashes: set[str] | None = None,
) -> tuple[list[DocumentChunk], int]:
    """Deterministically chunk one validated knowledge document into `DocumentChunk` records.

    Returns `(chunks, deduplicated_skipped_count)`.
    """
    active_config = config or ChunkingConfig()
    meta = document.metadata
    raw_sections = _parse_markdown_into_sections(
        content=document.content,
        fallback_title=meta.title,
    )
    substantive_sections = _filter_non_substantive_sections(raw_sections)
    parsed_sections = _coalesce_short_sections(
        substantive_sections,
        active_config,
    )

    chunks: list[DocumentChunk] = []
    dedup_skipped = 0
    local_hashes = seen_chunk_hashes if seen_chunk_hashes is not None else set()

    chunk_index = 0
    for section in parsed_sections:
        section_pieces = _build_section_chunks(section, active_config)
        for chunk_text, start_line, end_line in section_pieces:
            if len(chunks) >= active_config.max_chunks_per_document:
                return chunks, dedup_skipped

            chunk_hash = compute_content_sha256(chunk_text)
            if chunk_hash in local_hashes:
                dedup_skipped += 1
                continue
            local_hashes.add(chunk_hash)

            stable_chunk_id = (
                f"{meta.document_id}::v{meta.version}::c{chunk_index:03d}::{chunk_hash[:8]}"
            )
            section_breadcrumb = " > ".join(section.section_path)
            source_location = f"lines {start_line}-{end_line} | {section_breadcrumb}"

            chunks.append(
                DocumentChunk(
                    chunk_id=stable_chunk_id,
                    document_id=meta.document_id,
                    document_title=meta.title,
                    document_version=meta.version,
                    document_checksum_sha256=meta.content_checksum_sha256,
                    chunk_index=chunk_index,
                    text=chunk_text,
                    chunk_checksum_sha256=chunk_hash,
                    heading=section.heading,
                    section_path=list(section.section_path),
                    source_url=meta.canonical_source_url,
                    publisher=meta.publisher,
                    jurisdiction=meta.jurisdiction,
                    category=meta.category,
                    freshness_type=meta.freshness_type,
                    applicable_tax_or_financial_year=meta.applicable_tax_or_financial_year,
                    publication_date=meta.publication_date,
                    last_updated_date=meta.last_updated_date,
                    retrieval_date=meta.retrieval_date,
                    effective_from=meta.effective_from,
                    effective_until=meta.effective_until,
                    review_status=meta.review_status,
                    estimated_tokens=estimate_token_count(chunk_text),
                    token_estimate_method=TokenEstimateMethod.HEURISTIC_WORD_CHAR_APPROXIMATION,
                    start_line=start_line,
                    end_line=end_line,
                    source_location=source_location,
                    source_references=list(meta.source_references),
                    topics=list(meta.topics),
                    metadata_review_flags=list(meta.metadata_review_flags),
                )
            )
            chunk_index += 1

    return chunks, dedup_skipped


def chunk_documents(
    documents: Sequence[LoadedKnowledgeDocument],
    *,
    config: ChunkingConfig | None = None,
) -> tuple[list[DocumentChunk], int]:
    """Chunk an ordered collection of validated knowledge documents with corpus-wide deduplication."""
    active_config = config or ChunkingConfig()
    all_chunks: list[DocumentChunk] = []
    seen_hashes: set[str] = set()
    total_dedup_skipped = 0

    for doc in documents:
        doc_chunks, skipped = chunk_loaded_document(
            doc,
            config=active_config,
            seen_chunk_hashes=seen_hashes,
        )
        all_chunks.extend(doc_chunks)
        total_dedup_skipped += skipped

    return all_chunks, total_dedup_skipped
