"""Pure-Python deterministic Okapi BM25 tokenizer and scoring math (Phase 4.2).

Mathematical Formulation (Okapi BM25):
    For a query Q and candidate chunk D:
        score(D, Q) = sum_{t in Q} IDF(t) * [ f(t, D) * (k1 + 1) ]
                                          / [ f(t, D) + k1 * (1 - b + b * |D| / avgdl) ]

    where Robertson-Sparck Jones smoothed non-negative IDF is:
        IDF(t) = ln( (N - df(t) + 0.5) / (df(t) + 0.5) + 1.0 )

Design Principles:
- Zero external NLP or vector-search dependencies (standard library only).
- NFKC Unicode normalization handles curly quotes, narrow no-break spaces (U+202F),
  and fullwidth numerals consistently without mutating stored citation text.
- Preserves negations and financial qualifiers (`not`, `no`, `without`, `non`, `only`,
  `never`, `more`, `less`, `short`, `long`, `before`, `after`) by avoiding destructive
  stop-word removal from BM25 indexing.
- Applies conservative, finance-safe plural normalization (`etfs -> etf`, `indices -> index`,
  `taxes -> tax`) and normalizes key identifiers (`401(k) -> 401k`, `P/E -> pe`, `S&P -> sp`,
  `2026-27 -> 2026 2027`).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
import math
import re
import unicodedata

from pydantic import Field

from app.knowledge.models import KnowledgeBaseModel

# Conservative English plural -> singular lookup tailored to financial terminology.
# Avoids aggressive stemming that distorts domain words (e.g., never stems "taxation" -> "taxat").
FINANCIAL_PLURAL_NORMALIZATION: dict[str, str] = {
    "accounts": "account",
    "advisers": "adviser",
    "advisors": "advisor",
    "assets": "asset",
    "banks": "bank",
    "benefits": "benefit",
    "bonds": "bond",
    "borrowers": "borrower",
    "brackets": "bracket",
    "budgets": "budget",
    "cards": "card",
    "charges": "charge",
    "companies": "company",
    "contributions": "contribution",
    "costs": "cost",
    "credits": "credit",
    "currencies": "currency",
    "debts": "debt",
    "deductions": "deduction",
    "deposits": "deposit",
    "dividends": "dividend",
    "emergencies": "emergency",
    "emis": "emi",
    "equities": "equity",
    "etfs": "etf",
    "exemptions": "exemption",
    "expenses": "expense",
    "fees": "fee",
    "forms": "form",
    "frauds": "fraud",
    "funds": "fund",
    "gains": "gain",
    "goals": "goal",
    "guarantees": "guarantee",
    "horizons": "horizon",
    "incomes": "income",
    "indexes": "index",
    "indices": "index",
    "installments": "installment",
    "investments": "investment",
    "investors": "investor",
    "iras": "ira",
    "lenders": "lender",
    "limits": "limit",
    "loans": "loan",
    "losses": "loss",
    "markets": "market",
    "months": "month",
    "mortgages": "mortgage",
    "options": "option",
    "payments": "payment",
    "penalties": "penalty",
    "periods": "period",
    "plans": "plan",
    "portfolios": "portfolio",
    "prices": "price",
    "products": "product",
    "rates": "rate",
    "regulations": "regulation",
    "repayments": "repayment",
    "residents": "resident",
    "returns": "return",
    "risks": "risk",
    "rules": "rule",
    "savings": "saving",
    "scams": "scam",
    "schemes": "scheme",
    "securities": "security",
    "shares": "share",
    "slabs": "slab",
    "statuses": "status",
    "stocks": "stock",
    "strategies": "strategy",
    "taxes": "tax",
    "taxpayers": "taxpayer",
    "tenures": "tenure",
    "terms": "term",
    "thresholds": "threshold",
    "transactions": "transaction",
    "years": "year",
    "yields": "yield",
}

# Pure grammatical glue words excluded ONLY from the minimum-informative-term gate
# (so irrelevant queries cannot match solely on "how"/"to"/"the").
# Crucially: negations and qualifiers (`not`, `no`, `non`, `never`, `without`, `only`,
# `more`, `less`, `before`, `after`, `short`, `long`) are NEVER in this set.
NON_INFORMATIVE_GRAMMAR_WORDS: frozenset[str] = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "been",
        "being",
        "between",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "for",
        "from",
        "get",
        "had",
        "has",
        "have",
        "he",
        "her",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "me",
        "my",
        "of",
        "on",
        "or",
        "our",
        "she",
        "should",
        "so",
        "some",
        "than",
        "that",
        "the",
        "their",
        "them",
        "there",
        "these",
        "they",
        "this",
        "those",
        "to",
        "us",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
    }
)

# Token extraction pattern after financial compound normalization.
TOKEN_PATTERN = re.compile(r"[a-z0-9]+")


class BM25Config(KnowledgeBaseModel):
    """Configurable Okapi BM25 hyperparameters."""

    k1: float = Field(
        default=1.5,
        ge=0.0,
        le=5.0,
        description="Term-frequency saturation parameter (standard default: 1.5).",
    )
    b: float = Field(
        default=0.75,
        ge=0.0,
        le=1.0,
        description="Document-length normalization parameter (standard default: 0.75).",
    )


def tokenize_for_bm25(raw_text: str) -> list[str]:
    """Normalize Unicode and extract deterministic financial tokens without dropping negations."""
    # Step 1: NFKC Unicode normalization; preserve explicit U.S. jurisdiction markers BEFORE
    # lowercase folding so 'US'/'U.S.'/'United States' are never conflated with the English
    # pronoun 'us' and down-weighted to 0.05 (FC-020).
    nfkc_text = unicodedata.normalize("NFKC", raw_text)
    nfkc_text = re.sub(r"\bU\.S\.A\.?\b|\bU\.S\.(?=\s|[^A-Za-z]|$)", " usa ", nfkc_text)
    nfkc_text = re.sub(r"\bUnited\s+States\b", " usa ", nfkc_text, flags=re.IGNORECASE)
    nfkc_text = re.sub(r"\bUS\b", " usa ", nfkc_text)

    normalized = nfkc_text.lower()
    # Also promote lowercase 'us' in explicit financial/jurisdiction phrases ("us tax", "in the us").
    normalized = re.sub(
        r"\bus(?=\s+(?:tax|taxes|taxation|federal|income|capital|irs|sec|investor|investors|"
        r"citizen|citizens|resident|residents|market|markets|etf|etfs|ira|401k|401\s*\(\s*k\s*\)|"
        r"stock|stocks|bond|bonds|treasury|dollar|dollars|filing|bracket|brackets)\b)",
        "usa",
        normalized,
    )
    normalized = re.sub(r"\bin\s+the\s+us\b", "in the usa", normalized)

    # Step 2: Preserve high-value financial expressions before punctuation stripping.
    normalized = re.sub(r"\b401\s*\(\s*k\s*\)", "401k", normalized)
    normalized = re.sub(r"\bs\s*&\s*p\b", "sp", normalized)
    normalized = re.sub(r"\bp\s*/\s*e\b", "pe", normalized)
    normalized = re.sub(r"\b6\s*\(\s*1a\s*\)", "6_1a", normalized)
    normalized = re.sub(r"\bu\s*/\s*s\b", "section", normalized)
    # Expand shorthand fiscal/assessment year ranges: "2026-27" -> "2026 2027".
    normalized = re.sub(r"\b(20\d{2})\s*[-/]\s*(\d{2})\b", r"\1 20\2", normalized)
    # Remove thousands commas inside both Western (`50,000`, `1,234,567`) and Indian
    # (`1,00,000`, `12,50,000`, `1,25,00,000`) numeric groupings without merging 2-digit lists (FC-020).
    normalized = re.sub(
        r"(?<=\d),(?=(?:\d{2},)*\d{3}\b|\d{3}(?:,\d{3})*\b)",
        "",
        normalized,
    )
    # Restore clean underscoreless `61a` token.
    normalized = normalized.replace("6_1a", "61a")

    # Step 3: Extract alphanumeric tokens and apply conservative plural normalization.
    raw_tokens = TOKEN_PATTERN.findall(normalized)
    tokens: list[str] = []
    for token in raw_tokens:
        tokens.append(FINANCIAL_PLURAL_NORMALIZATION.get(token, token))
    return tokens


def extract_informative_terms(tokens: Iterable[str]) -> set[str]:
    """Return distinct query/chunk terms excluding pure grammar glue words."""
    return {
        tok
        for tok in tokens
        if len(tok) >= 2 and tok not in NON_INFORMATIVE_GRAMMAR_WORDS
    }


def compute_bm25_idf(total_documents: int, document_frequency: int) -> float:
    """Compute smoothed non-negative Robertson-Sparck Jones IDF."""
    if total_documents <= 0 or document_frequency <= 0:
        return 0.0
    numerator = (total_documents - document_frequency) + 0.5
    denominator = document_frequency + 0.5
    return math.log((numerator / denominator) + 1.0)


def compute_bm25_document_score(
    *,
    query_tokens: list[str],
    doc_term_freqs: Counter[str],
    doc_length: int,
    avg_doc_length: float,
    total_documents: int,
    document_frequencies: dict[str, int],
    config: BM25Config,
) -> tuple[float, list[str]]:
    """Compute Okapi BM25 score and sorted list of unique matched query terms for one chunk."""
    if not query_tokens or doc_length <= 0 or avg_doc_length <= 0.0:
        return 0.0, []

    total_score = 0.0
    matched_terms: set[str] = set()
    # Evaluate each distinct query term once (weighted by query term count if repeated).
    query_counts = Counter(query_tokens)

    length_norm = 1.0 - config.b + config.b * (doc_length / avg_doc_length)
    for term, q_count in query_counts.items():
        term_freq = doc_term_freqs.get(term, 0)
        if term_freq <= 0:
            continue
        doc_freq = document_frequencies.get(term, 0)
        if doc_freq <= 0:
            continue
        idf = compute_bm25_idf(total_documents, doc_freq)
        tf_component = (term_freq * (config.k1 + 1.0)) / (term_freq + config.k1 * length_norm)
        # Down-weight purely grammatical glue words ('and', 'the', 'its', 'of') so accidental
        # pronoun matches cannot outrank substantive section terms, while preserving negations
        # and financial qualifiers ('not', 'no', 'without', 'before', 'after') at full 1.0 weight.
        term_weight = 0.05 if term in NON_INFORMATIVE_GRAMMAR_WORDS else 1.0
        total_score += term_weight * q_count * idf * tf_component
        matched_terms.add(term)

    return total_score, sorted(matched_terms)


def compute_token_jaccard(tokens_a: set[str], tokens_b: set[str]) -> float:
    """Compute Jaccard similarity over two token sets for duplicate/overlap pruning."""
    if not tokens_a or not tokens_b:
        return 0.0
    union_size = len(tokens_a | tokens_b)
    if union_size == 0:
        return 0.0
    return len(tokens_a & tokens_b) / union_size
