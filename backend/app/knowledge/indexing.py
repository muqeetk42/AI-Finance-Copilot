"""In-memory deterministic BM25 index over chunked local financial knowledge documents (Phase 4.2).

Design & Resource Characteristics:
- Built strictly in memory from local validated `KnowledgeCatalog` documents (~65 KB corpus,
  milliseconds to build, negligible RAM footprint suitable for any ordinary laptop).
- Tracks a cryptographic corpus fingerprint (`index_fingerprint_sha256`) covering every
  document's ID, version, content SHA-256, review status, and chunking/BM25 configuration so
  any modification, addition, removal, or review-status change cleanly triggers index rebuild.
- Keeps original `DocumentChunk.text` completely unmodified for faithful citations while
  indexing normalized heading + title + topic + body tokens for BM25 lexical lookup.
- Computes BM25 scores strictly over metadata-pre-filtered eligible chunk IDs with
  100% deterministic tie-breaking.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
import hashlib
import json
import sys
import time
import tracemalloc

from app.knowledge.catalog import KnowledgeCatalog
from app.knowledge.chunking import chunk_documents
from app.knowledge.models import LoadedKnowledgeDocument
from app.knowledge.ranking import (
    BM25Config,
    compute_bm25_document_score,
    extract_informative_terms,
    tokenize_for_bm25,
)
from app.knowledge.retrieval_models import (
    ChunkingConfig,
    DocumentChunk,
    IndexResourceMetrics,
)


def compute_catalog_fingerprint(
    documents: Sequence[LoadedKnowledgeDocument],
    *,
    chunking_config: ChunkingConfig,
    bm25_config: BM25Config,
) -> str:
    """Compute a deterministic SHA-256 fingerprint detecting any eligibility, metadata, or config change."""
    doc_records = sorted(
        (
            doc.metadata.document_id,
            doc.metadata.version,
            doc.metadata.content_checksum_sha256,
            doc.metadata.review_status.value,
            doc.metadata.jurisdiction.value,
            doc.metadata.freshness_type.value,
            doc.metadata.category.value,
            doc.metadata.applicable_tax_or_financial_year,
            str(doc.metadata.effective_from),
            str(doc.metadata.effective_until),
            str(doc.metadata.publication_date),
            str(doc.metadata.last_updated_date),
            str(doc.metadata.retrieval_date),
            doc.metadata.supersedes_document_id or "",
            doc.metadata.title,
            doc.metadata.publisher,
            doc.metadata.canonical_source_url,
            tuple(doc.metadata.topics),
            tuple(doc.metadata.source_references),
            tuple(doc.metadata.metadata_review_flags),
        )
        for doc in documents
    )
    payload = {
        "documents": doc_records,
        "chunking": chunking_config.model_dump(mode="json"),
        "bm25": bm25_config.model_dump(mode="json"),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _estimate_container_bytes(obj: object, seen: set[int] | None = None) -> int:
    """Approximate recursive Python heap footprint in bytes for lightweight telemetry."""
    if seen is None:
        seen = set()
    obj_id = id(obj)
    if obj_id in seen:
        return 0
    seen.add(obj_id)

    size = sys.getsizeof(obj)
    if isinstance(obj, dict):
        for k, v in obj.items():
            size += _estimate_container_bytes(k, seen)
            size += _estimate_container_bytes(v, seen)
    elif isinstance(obj, (list, tuple, set, frozenset)):
        for item in obj:
            size += _estimate_container_bytes(item, seen)
    return size


class LocalBM25Index:
    """In-memory Okapi BM25 index supporting metadata-first subset scoring and rebuilds."""

    def __init__(
        self,
        *,
        chunks: list[DocumentChunk],
        source_document_count: int,
        source_total_bytes: int,
        deduplicated_chunks_skipped: int,
        chunking_config: ChunkingConfig,
        bm25_config: BM25Config,
        index_fingerprint_sha256: str,
        build_time_ms: float,
        measured_tracemalloc_delta_bytes: int,
    ) -> None:
        self._chunks: tuple[DocumentChunk, ...] = tuple(chunks)
        self._chunks_by_id: dict[str, DocumentChunk] = {c.chunk_id: c for c in chunks}
        self._chunking_config = chunking_config
        self._bm25_config = bm25_config
        self._fingerprint = index_fingerprint_sha256

        # Build deterministic per-chunk token frequency tables and corpus DF statistics.
        self._term_freqs_by_chunk_id: dict[str, Counter[str]] = {}
        self._informative_terms_by_chunk_id: dict[str, set[str]] = {}
        self._doc_lengths: dict[str, int] = {}
        self._document_frequencies: dict[str, int] = {}

        total_token_count = 0
        for chunk in self._chunks:
            # Index the chunk's own specific section heading once alongside `chunk.text`
            # (which already begins with its breadcrumb path) plus curated topic tags once
            # (so metaphor titles like "Save for a Rainy Day" stay discoverable under
            # "emergency_fund") without triple-counting top-level document titles.
            searchable_text = (
                f"{chunk.heading}\n"
                f"{' '.join(chunk.topics)}\n"
                f"{chunk.text}"
            )
            tokens = tokenize_for_bm25(searchable_text)
            tf = Counter(tokens)
            self._term_freqs_by_chunk_id[chunk.chunk_id] = tf
            self._informative_terms_by_chunk_id[chunk.chunk_id] = extract_informative_terms(tokens)
            doc_len = len(tokens)
            self._doc_lengths[chunk.chunk_id] = doc_len
            total_token_count += doc_len
            for unique_term in tf:
                self._document_frequencies[unique_term] = (
                    self._document_frequencies.get(unique_term, 0) + 1
                )

        self._total_chunks = len(self._chunks)
        self._avg_doc_length = (
            total_token_count / self._total_chunks if self._total_chunks > 0 else 0.0
        )

        # Compute transparent resource and chunk-size telemetry.
        chunk_token_counts = [c.estimated_tokens for c in self._chunks]
        min_tok = min(chunk_token_counts) if chunk_token_counts else 0
        max_tok = max(chunk_token_counts) if chunk_token_counts else 0
        avg_tok = (
            round(sum(chunk_token_counts) / len(chunk_token_counts), 2)
            if chunk_token_counts
            else 0.0
        )
        structural_bytes = (
            _estimate_container_bytes(self._term_freqs_by_chunk_id)
            + _estimate_container_bytes(self._document_frequencies)
            + _estimate_container_bytes(self._doc_lengths)
            + sum(len(c.text.encode("utf-8")) for c in self._chunks)
        )
        estimated_mem = max(measured_tracemalloc_delta_bytes, structural_bytes)

        self._metrics = IndexResourceMetrics(
            total_source_documents=source_document_count,
            total_source_bytes=source_total_bytes,
            total_chunks=self._total_chunks,
            deduplicated_chunks_skipped=deduplicated_chunks_skipped,
            min_chunk_tokens=min_tok,
            average_chunk_tokens=avg_tok,
            max_chunk_tokens=max_tok,
            vocabulary_size=len(self._document_frequencies),
            index_build_time_ms=round(build_time_ms, 3),
            estimated_index_memory_bytes=estimated_mem,
            index_fingerprint_sha256=index_fingerprint_sha256,
        )

    @classmethod
    def from_catalog(
        cls,
        catalog: KnowledgeCatalog,
        *,
        chunking_config: ChunkingConfig | None = None,
        bm25_config: BM25Config | None = None,
        enable_memory_profiling: bool = False,
    ) -> "LocalBM25Index":
        """Chunk all valid documents in `catalog` and construct a fresh in-memory BM25 index.

        Production Safety (FC-010):
        - Global `tracemalloc` profiling is OFF by default so production index builds
          never mutate interpreter-wide allocator hooks or degrade runtime latency.
        - When `enable_memory_profiling=True` is explicitly requested (e.g. offline
          benchmarks), `tracemalloc` state is strictly restored inside `try...finally`
          even if an exception occurs during chunking or indexing.
        """
        active_chunk_cfg = chunking_config or ChunkingConfig()
        active_bm25_cfg = bm25_config or BM25Config()
        docs = catalog.get_all_documents()

        started_tracemalloc_here = False
        mem_before = 0
        mem_final = 0
        start_time = time.perf_counter()

        try:
            if enable_memory_profiling:
                if not tracemalloc.is_tracing():
                    tracemalloc.start()
                    started_tracemalloc_here = True
                mem_before, _ = tracemalloc.get_traced_memory()

            chunks, dedup_skipped = chunk_documents(docs, config=active_chunk_cfg)
            fingerprint = compute_catalog_fingerprint(
                docs,
                chunking_config=active_chunk_cfg,
                bm25_config=active_bm25_cfg,
            )
            total_source_bytes = sum(d.size_bytes for d in docs)

            # Build index internals inside timing window.
            elapsed_so_far_ms = (time.perf_counter() - start_time) * 1000.0
            mem_after_chunk = (
                tracemalloc.get_traced_memory()[0] if enable_memory_profiling else 0
            )
            instance = cls(
                chunks=chunks,
                source_document_count=len(docs),
                source_total_bytes=total_source_bytes,
                deduplicated_chunks_skipped=dedup_skipped,
                chunking_config=active_chunk_cfg,
                bm25_config=active_bm25_cfg,
                index_fingerprint_sha256=fingerprint,
                build_time_ms=elapsed_so_far_ms,
                measured_tracemalloc_delta_bytes=(
                    max(0, mem_after_chunk - mem_before)
                    if enable_memory_profiling
                    else 0
                ),
            )
            total_build_ms = (time.perf_counter() - start_time) * 1000.0
            if enable_memory_profiling:
                mem_final, _ = tracemalloc.get_traced_memory()
        finally:
            if started_tracemalloc_here and tracemalloc.is_tracing():
                tracemalloc.stop()

        # Refresh final metrics including posting-table build latency and structural/profiled RAM.
        final_mem_bytes = max(
            instance._metrics.estimated_index_memory_bytes,
            max(0, mem_final - mem_before) if enable_memory_profiling else 0,
        )
        instance._metrics = instance._metrics.model_copy(
            update={
                "index_build_time_ms": round(total_build_ms, 3),
                "estimated_index_memory_bytes": final_mem_bytes,
            }
        )
        return instance

    @property
    def chunks(self) -> tuple[DocumentChunk, ...]:
        """Return all indexed chunks in deterministic manifest order."""
        return self._chunks

    @property
    def metrics(self) -> IndexResourceMetrics:
        """Return chunk-size, vocabulary, build-time, and RAM footprint telemetry."""
        return self._metrics

    @property
    def document_frequencies(self) -> dict[str, int]:
        """Return copy of corpus-wide term document-frequency counts."""
        return dict(self._document_frequencies)

    @property
    def fingerprint(self) -> str:
        """Return SHA-256 fingerprint of the catalog and index parameters."""
        return self._fingerprint

    def get_informative_terms(self, chunk_id: str) -> set[str]:
        """Return informative lexical terms of a chunk for overlap/dedup pruning."""
        return self._informative_terms_by_chunk_id.get(chunk_id, set())

    def needs_rebuild(self, catalog: KnowledgeCatalog) -> bool:
        """Return True if any document, checksum, or review status changed since index build."""
        current_fp = compute_catalog_fingerprint(
            catalog.get_all_documents(),
            chunking_config=self._chunking_config,
            bm25_config=self._bm25_config,
        )
        return current_fp != self._fingerprint

    def score_eligible_chunks(
        self,
        *,
        query_tokens: list[str],
        eligible_chunk_ids: Iterable[str],
    ) -> list[tuple[DocumentChunk, float, list[str]]]:
        """Rank strictly the metadata-eligible chunks using Okapi BM25 with deterministic tie-breaking.

        Tie-breaking order (100% deterministic across platforms):
            1. Higher BM25 score (rounded to 8 decimals to prevent float-jitter ties)
            2. Lexicographically smaller `document_id`
            3. Smaller `chunk_index`
            4. Lexicographically smaller `chunk_id`
        """
        eligible_list = [
            self._chunks_by_id[cid]
            for cid in eligible_chunk_ids
            if cid in self._chunks_by_id
        ]
        if not eligible_list or not query_tokens:
            return []

        scored: list[tuple[DocumentChunk, float, list[str]]] = []
        for chunk in eligible_list:
            tf = self._term_freqs_by_chunk_id[chunk.chunk_id]
            doc_len = self._doc_lengths[chunk.chunk_id]
            score, matched_terms = compute_bm25_document_score(
                query_tokens=query_tokens,
                doc_term_freqs=tf,
                doc_length=doc_len,
                avg_doc_length=self._avg_doc_length,
                total_documents=self._total_chunks,
                document_frequencies=self._document_frequencies,
                config=self._bm25_config,
            )
            if score > 0.0:
                scored.append((chunk, score, matched_terms))

        scored.sort(
            key=lambda item: (
                -round(item[1], 8),
                item[0].document_id,
                item[0].chunk_index,
                item[0].chunk_id,
            )
        )
        return scored
