"""Structured backend-owned currency model, resolution rules, and drift safeguards (Phase 5.1B).

Design Guarantees (FC-001):
- Zero external APIs, exchange-rate lookups, currency conversions, or LLM/service imports.
- Supports an initial practical 11-currency registry with ISO 4217 minor-unit precision:
  * 0 decimals: JPY, KRW
  * 2 decimals: INR, USD, CAD, AUD, EUR, GBP, CNY
  * 3 decimals: KWD, BHD
- Strict ambiguity discipline:
  * Bare `$` or `"dollars"` NEVER silently maps to `USD` (stays `ambiguous_symbol`).
  * Bare `¥` NEVER silently maps to `JPY` or `CNY` (stays `ambiguous_symbol`).
  * Currency-neutral calculations stay `unspecified` (`code=None`, `display_label=None`).
  * Currency NEVER implies sovereign tax jurisdiction.
- Scoped conversation inheritance:
  * Only inherits currency from an immediately relevant same-topic prior USER turn
    when the current message is a genuine follow-up; never scans unrelated turns and
    never trusts assistant messages.
- Narrow explanation currency-consistency safeguard:
  * Inspects numeric-associated currency markers in Round-2 AI prose to catch obvious
    currency drift (e.g., `$` / `USD` -> `₹` / `INR`, or invented currency on neutral
    inputs) without falsely rejecting legitimate non-numeric educational mentions of
    other currencies.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum
import re

from pydantic import BaseModel, ConfigDict, Field

from app.finance.models import DEFAULT_MONETARY_DECIMALS


# ------------------------------------------------------------------------------
# Supported Currency Registry (11 Currencies with Exact Minor-Unit Precision)
# ------------------------------------------------------------------------------


@dataclass(frozen=True)
class CurrencySpec:
    """Immutable metadata for a supported ISO 4217 currency."""

    code: str
    name: str
    display_label: str
    symbol: str
    minor_unit_decimals: int


SUPPORTED_CURRENCIES: dict[str, CurrencySpec] = {
    "INR": CurrencySpec(
        code="INR",
        name="Indian Rupee",
        display_label="INR",
        symbol="₹",
        minor_unit_decimals=2,
    ),
    "USD": CurrencySpec(
        code="USD",
        name="US Dollar",
        display_label="USD",
        symbol="US$",
        minor_unit_decimals=2,
    ),
    "CAD": CurrencySpec(
        code="CAD",
        name="Canadian Dollar",
        display_label="CAD",
        symbol="CA$",
        minor_unit_decimals=2,
    ),
    "AUD": CurrencySpec(
        code="AUD",
        name="Australian Dollar",
        display_label="AUD",
        symbol="A$",
        minor_unit_decimals=2,
    ),
    "EUR": CurrencySpec(
        code="EUR",
        name="Euro",
        display_label="EUR",
        symbol="€",
        minor_unit_decimals=2,
    ),
    "GBP": CurrencySpec(
        code="GBP",
        name="British Pound Sterling",
        display_label="GBP",
        symbol="£",
        minor_unit_decimals=2,
    ),
    "JPY": CurrencySpec(
        code="JPY",
        name="Japanese Yen",
        display_label="JPY",
        symbol="JP¥",
        minor_unit_decimals=0,
    ),
    "CNY": CurrencySpec(
        code="CNY",
        name="Chinese Yuan Renminbi",
        display_label="CNY",
        symbol="CN¥",
        minor_unit_decimals=2,
    ),
    "KRW": CurrencySpec(
        code="KRW",
        name="South Korean Won",
        display_label="KRW",
        symbol="₩",
        minor_unit_decimals=0,
    ),
    "KWD": CurrencySpec(
        code="KWD",
        name="Kuwaiti Dinar",
        display_label="KWD",
        symbol="KD",
        minor_unit_decimals=3,
    ),
    "BHD": CurrencySpec(
        code="BHD",
        name="Bahraini Dinar",
        display_label="BHD",
        symbol="BD",
        minor_unit_decimals=3,
    ),
}

_DOLLAR_ISO_CODES: frozenset[str] = frozenset({"USD", "CAD", "AUD"})
_YEN_YUAN_ISO_CODES: frozenset[str] = frozenset({"JPY", "CNY"})


class CurrencyResolutionStatus(str, Enum):
    """Explicit backend currency resolution outcome."""

    RESOLVED = "resolved"
    UNSPECIFIED = "unspecified"
    AMBIGUOUS_SYMBOL = "ambiguous_symbol"
    CONFLICTING = "conflicting"


class CurrencyProvenance(str, Enum):
    """Exact origin of a calculation's currency metadata."""

    CURRENT_USER_MESSAGE = "current_user_message"
    INHERITED_SAME_TOPIC_USER_TURN = "inherited_same_topic_user_turn"
    NONE = "none"


class CurrencyContext(BaseModel):
    """Immutable structured currency metadata propagated end-to-end per calculation."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str | None = Field(
        default=None,
        description="Resolved ISO 4217 currency code (e.g., 'USD', 'INR', 'CAD', 'JPY', 'KWD'), or null when unresolved.",
    )
    display_label: str | None = Field(
        default=None,
        description="Backend-owned display label (e.g., 'USD', 'INR', 'CAD', '$', '¥') or null when currency-neutral.",
    )
    symbol: str | None = Field(
        default=None,
        description="Display symbol associated with the currency or ambiguous marker, or null when unspecified.",
    )
    minor_unit_decimals: int = Field(
        default=DEFAULT_MONETARY_DECIMALS,
        ge=0,
        le=3,
        description="Minor-unit decimal precision applied to monetary inputs and outputs (0, 2, or 3).",
    )
    resolution_status: CurrencyResolutionStatus = Field(
        default=CurrencyResolutionStatus.UNSPECIFIED,
        description="Whether currency was explicitly resolved, unspecified, an ambiguous symbol, or conflicting.",
    )
    provenance: CurrencyProvenance = Field(
        default=CurrencyProvenance.NONE,
        description="Where the currency context originated (current user turn, same-topic prior user turn, or none).",
    )
    detected_markers: list[str] = Field(
        default_factory=list,
        description="Normalized currency codes or ambiguity sentinels observed during resolution.",
    )
    ambiguity_note: str | None = Field(
        default=None,
        description="Explicit clarification note when an ambiguous symbol ('$', '¥') or conflict was observed.",
    )

    @property
    def is_resolved(self) -> bool:
        return self.resolution_status == CurrencyResolutionStatus.RESOLVED and self.code is not None

    @property
    def is_conflicting(self) -> bool:
        return self.resolution_status == CurrencyResolutionStatus.CONFLICTING

    @property
    def formatter_label(self) -> str | None:
        """Return a safe label for deterministic text formatting without ever fabricating currency."""
        if self.resolution_status == CurrencyResolutionStatus.RESOLVED and self.code:
            return self.code
        if self.resolution_status == CurrencyResolutionStatus.AMBIGUOUS_SYMBOL and self.display_label:
            return self.display_label
        return None


def make_unspecified_currency_context() -> CurrencyContext:
    """Return the canonical currency-neutral `CurrencyContext`."""
    return CurrencyContext(
        code=None,
        display_label=None,
        symbol=None,
        minor_unit_decimals=DEFAULT_MONETARY_DECIMALS,
        resolution_status=CurrencyResolutionStatus.UNSPECIFIED,
        provenance=CurrencyProvenance.NONE,
        detected_markers=[],
        ambiguity_note=None,
    )


def make_resolved_currency_context(
    currency_code: str,
    *,
    provenance: CurrencyProvenance = CurrencyProvenance.CURRENT_USER_MESSAGE,
) -> CurrencyContext:
    """Construct a validated `CurrencyContext` for one of the 11 supported ISO currencies."""
    normalized_code = currency_code.strip().upper()
    spec = SUPPORTED_CURRENCIES.get(normalized_code)
    if spec is None:
        raise ValueError(
            f"Unsupported currency code '{currency_code}'. "
            f"Supported currencies: {sorted(SUPPORTED_CURRENCIES)}."
        )
    return CurrencyContext(
        code=spec.code,
        display_label=spec.display_label,
        symbol=spec.symbol,
        minor_unit_decimals=spec.minor_unit_decimals,
        resolution_status=CurrencyResolutionStatus.RESOLVED,
        provenance=provenance,
        detected_markers=[spec.code],
        ambiguity_note=None,
    )


# ------------------------------------------------------------------------------
# Deterministic Pattern Registry (Compound ISO+Symbol Matched Before Bare Symbols)
# ------------------------------------------------------------------------------

# Ordered most-specific first so compound tokens like "CAD $10,000", "US$15,000",
# "AUD $5,000", "CN¥500", "JP¥10,000" are stripped cleanly before bare `$` / `¥`.
_EXPLICIT_CURRENCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "CAD",
        re.compile(
            r"(?:\b(?:CAD|CA|CAN)\s*\$\s*\d|\bC\$\s*\d|\bCAD\b|\bCanadian\s+dollars?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "AUD",
        re.compile(
            r"(?:\b(?:AUD|AU|AUS)\s*\$\s*\d|\bA\$\s*\d|\bAUD\b|\bAustralian\s+dollars?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "USD",
        re.compile(
            r"(?:\b(?:USD|US)\s*\$\s*\d|\bUSD\b|\bU\.?S\.?\s+dollars?\b|\bAmerican\s+dollars?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "INR",
        re.compile(
            r"(?:₹\s*\d|₹|\bINR\b|\bRs\.?\s*\d|\bIndian\s+rupees?\b|\brupees?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "EUR",
        re.compile(
            r"(?:€\s*\d|€|\bEUR\b|\beuros?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "GBP",
        re.compile(
            r"(?:£\s*\d|£|\bGBP\b|\bBritish\s+pounds?\b|\bpounds?\s+sterling\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "CNY",
        re.compile(
            r"(?:\b(?:CNY|CN|RMB)\s*¥\s*\d|\bCNY\b|\bRMB\b|\bChinese\s+yuan\b|\brenminbi\b|\byuan\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "JPY",
        re.compile(
            r"(?:\b(?:JPY|JP)\s*¥\s*\d|\bJPY\b|\bJapanese\s+yen\b|\byen\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "KRW",
        re.compile(
            r"(?:₩\s*\d|₩|\bKRW\b|\b(?:South\s+)?Korean\s+won\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "KWD",
        re.compile(
            r"(?:\bKWD\b|\bKD\s*\d|\bKuwaiti\s+dinars?\b)",
            re.IGNORECASE,
        ),
    ),
    (
        "BHD",
        re.compile(
            r"(?:\bBHD\b|\bBD\s*\d|\bBahraini\s+dinars?\b)",
            re.IGNORECASE,
        ),
    ),
)

_AMBIGUOUS_DOLLAR_PATTERN = re.compile(
    r"(?:(?<![A-Za-z])\$\s*\d|\bdollars?\b)",
    re.IGNORECASE,
)
_AMBIGUOUS_YEN_PATTERN = re.compile(r"(?:(?<![A-Za-z])¥\s*\d|¥)")

# Numeric-associated currency patterns used BOTH for:
# (a) distinguishing genuinely conflicting monetary calculation inputs from conceptual
#     multi-currency prose, and
# (b) detecting obvious currency drift in Round-2 AI explanations without falsely
#     rejecting legitimate non-numeric educational mentions of other currencies.
_NUMERIC_CURRENCY_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "CAD",
        re.compile(
            r"(?:\b(?:CAD|CA|CAN)\s*\$?\s*\d|\bC\$\s*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:CAD\b|Canadian\s+dollars?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "AUD",
        re.compile(
            r"(?:\b(?:AUD|AU|AUS)\s*\$?\s*\d|\bA\$\s*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:AUD\b|Australian\s+dollars?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "USD",
        re.compile(
            r"(?:\b(?:USD|US)\s*\$?\s*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:USD\b|U\.?S\.?\s+dollars?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "INR",
        re.compile(
            r"(?:₹[\s\u202f\u00a0]*\d|\b(?:INR|Rs\.?)[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:lakh|lakhs|crore|crores)?\s*(?:INR\b|Indian\s+rupees?\b|rupees?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "EUR",
        re.compile(
            r"(?:€[\s\u202f\u00a0]*\d|\bEUR[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:EUR\b|euros?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "GBP",
        re.compile(
            r"(?:£[\s\u202f\u00a0]*\d|\bGBP[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:GBP\b|British\s+pounds?\b|pounds?\s+sterling\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "CNY",
        re.compile(
            r"(?:\b(?:CNY|CN|RMB)\s*¥?[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:CNY\b|RMB\b|Chinese\s+yuan\b|yuan\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "JPY",
        re.compile(
            r"(?:\b(?:JPY|JP)\s*¥?[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:JPY\b|Japanese\s+yen\b|yen\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "KRW",
        re.compile(
            r"(?:₩[\s\u202f\u00a0]*\d|\bKRW[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:KRW\b|(?:South\s+)?Korean\s+won\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "KWD",
        re.compile(
            r"(?:\b(?:KWD|KD)[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:KWD\b|Kuwaiti\s+dinars?\b))",
            re.IGNORECASE,
        ),
    ),
    (
        "BHD",
        re.compile(
            r"(?:\b(?:BHD|BD)[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:BHD\b|Bahraini\s+dinars?\b))",
            re.IGNORECASE,
        ),
    ),
)

_NUMERIC_AMBIGUOUS_DOLLAR_PATTERN = re.compile(
    r"(?:(?<![A-Za-z])\$[\s\u202f\u00a0]*\d|\d[\d,\u202f\u00a0]*(?:\.\d+)?\s*(?:k|million|billion)?\s*dollars?\b)",
    re.IGNORECASE,
)
_NUMERIC_AMBIGUOUS_YEN_PATTERN = re.compile(r"(?<![A-Za-z])¥[\s\u202f\u00a0]*\d")


def extract_currency_markers_from_text(
    text: str,
    *,
    numeric_only: bool = False,
) -> set[str]:
    """Extract normalized currency codes and ambiguity sentinels from `text`.

    Compound ISO+symbol expressions (e.g. `CAD $10,000`, `US$15,000`) are matched
    and stripped before checking bare `$` or `¥` so they never register as conflicts.
    """
    if not text:
        return set()

    found: set[str] = set()
    residual = text
    patterns = _NUMERIC_CURRENCY_PATTERNS if numeric_only else _EXPLICIT_CURRENCY_PATTERNS

    for code, pattern in patterns:
        if pattern.search(residual):
            found.add(code)
            residual = pattern.sub(" ", residual)

    dollar_pat = _NUMERIC_AMBIGUOUS_DOLLAR_PATTERN if numeric_only else _AMBIGUOUS_DOLLAR_PATTERN
    yen_pat = _NUMERIC_AMBIGUOUS_YEN_PATTERN if numeric_only else _AMBIGUOUS_YEN_PATTERN

    if dollar_pat.search(residual):
        # Bare `$` in the same text as an explicit dollar ISO code (e.g., "USD 2,000 and $300")
        # is compatible with that explicit dollar code rather than a separate conflict.
        if not (found & _DOLLAR_ISO_CODES):
            found.add("AMBIGUOUS_DOLLAR")

    if yen_pat.search(residual):
        if not (found & _YEN_YUAN_ISO_CODES):
            found.add("AMBIGUOUS_YEN")

    return found


def resolve_currency_from_text(
    text: str,
    *,
    provenance: CurrencyProvenance = CurrencyProvenance.CURRENT_USER_MESSAGE,
) -> CurrencyContext:
    """Resolve structured `CurrencyContext` deterministically from one user message."""
    markers = extract_currency_markers_from_text(text, numeric_only=False)
    if not markers:
        return make_unspecified_currency_context()

    # Multiple distinct currency markers in the same prompt -> conflicting.
    if len(markers) > 1:
        sorted_markers = sorted(markers)
        return CurrencyContext(
            code=None,
            display_label=None,
            symbol=None,
            minor_unit_decimals=DEFAULT_MONETARY_DECIMALS,
            resolution_status=CurrencyResolutionStatus.CONFLICTING,
            provenance=provenance,
            detected_markers=sorted_markers,
            ambiguity_note=(
                f"Detected multiple incompatible currency markers ({', '.join(sorted_markers)}). "
                "Finance Copilot does not convert currencies or combine mixed-currency amounts."
            ),
        )

    single_marker = next(iter(markers))
    if single_marker == "AMBIGUOUS_DOLLAR":
        return CurrencyContext(
            code=None,
            display_label="$",
            symbol="$",
            minor_unit_decimals=DEFAULT_MONETARY_DECIMALS,
            resolution_status=CurrencyResolutionStatus.AMBIGUOUS_SYMBOL,
            provenance=provenance,
            detected_markers=["AMBIGUOUS_DOLLAR"],
            ambiguity_note=(
                "The '$' / 'dollars' label is shared across multiple dollar-denominated currencies; "
                "amounts are preserved with '$' without assuming a specific country's currency."
            ),
        )

    if single_marker == "AMBIGUOUS_YEN":
        return CurrencyContext(
            code=None,
            display_label="¥",
            symbol="¥",
            minor_unit_decimals=DEFAULT_MONETARY_DECIMALS,
            resolution_status=CurrencyResolutionStatus.AMBIGUOUS_SYMBOL,
            provenance=provenance,
            detected_markers=["AMBIGUOUS_YEN"],
            ambiguity_note=(
                "The '¥' symbol is shared across currencies with different minor-unit conventions "
                "(0 or 2 decimal places); specify an explicit 3-letter ISO currency code for exact minor-unit rounding."
            ),
        )

    return make_resolved_currency_context(single_marker, provenance=provenance)


def has_conflicting_monetary_currencies(text: str) -> tuple[bool, list[str]]:
    """Distinguish genuinely conflicting monetary calculation inputs from conceptual currency mentions.

    Examples:
    - "Invest $5,000 initially and ₹10,000 every month" -> `(True, ['AMBIGUOUS_DOLLAR', 'INR'])`
    - "Calculate EMI on CAD $10,000 at 8% for 36 months" -> `(False, ['CAD'])`
    - "Explain how inflation affects USD and EUR savings" -> `(False, [])` (no numeric conflict!)
    """
    numeric_markers = extract_currency_markers_from_text(text, numeric_only=True)
    if len(numeric_markers) >= 2:
        return True, sorted(numeric_markers)
    return False, sorted(numeric_markers)


def resolve_currency_for_calculation(
    current_user_message: str,
    *,
    same_topic_prior_user_texts: Sequence[str] = (),
    allow_follow_up_inheritance: bool = False,
) -> CurrencyContext:
    """Resolve currency for a calculation with strict scoped follow-up inheritance (Section 8).

    Rules:
    1. Always resolve from `current_user_message` first.
    2. If the current turn already specifies a currency (resolved, ambiguous symbol,
       or conflicting), return it directly without inspecting history.
    3. Only when `current_user_message` is `unspecified` AND `allow_follow_up_inheritance`
       is True, inspect `same_topic_prior_user_texts` (prior USER turns on the same
       calculation topic only — NEVER assistant replies or unrelated turns).
    4. Inherit the most recent consistent prior currency; if prior same-topic user turns
       contain conflicting currencies, remain `unspecified` rather than guessing.
    """
    current_ctx = resolve_currency_from_text(
        current_user_message,
        provenance=CurrencyProvenance.CURRENT_USER_MESSAGE,
    )
    if current_ctx.resolution_status != CurrencyResolutionStatus.UNSPECIFIED:
        return current_ctx

    if not allow_follow_up_inheritance or not same_topic_prior_user_texts:
        return current_ctx

    # Walk backwards through same-topic prior user turns only, adopting the most recent
    # non-conflicting currency context.
    for prior_text in reversed(same_topic_prior_user_texts):
        prior_ctx = resolve_currency_from_text(
            prior_text,
            provenance=CurrencyProvenance.INHERITED_SAME_TOPIC_USER_TURN,
        )
        if prior_ctx.resolution_status == CurrencyResolutionStatus.UNSPECIFIED:
            continue
        if prior_ctx.resolution_status == CurrencyResolutionStatus.CONFLICTING:
            return make_unspecified_currency_context()
        return prior_ctx

    return current_ctx


# ------------------------------------------------------------------------------
# Narrow Explanation Currency-Consistency Safeguard (Section 10)
# ------------------------------------------------------------------------------


@dataclass(frozen=True)
class CurrencySafeguardResult:
    """Outcome of checking a Round-2 AI explanation against the calculation's CurrencyContext."""

    is_consistent: bool
    reason: str | None = None
    detected_output_markers: tuple[str, ...] = ()


def check_explanation_currency_consistency(
    *,
    currency_context: CurrencyContext,
    explanation_text: str,
) -> CurrencySafeguardResult:
    """Detect obvious currency drift attached to numeric values in Round-2 AI prose.

    Design Guarantees (Section 10):
    - Checks ONLY numeric-associated currency markers (`₹ 14,444.88`, `USD 12,561.57`,
      `$1,157.63`) so legitimate non-numeric educational references (e.g., "does not
      convert between USD and EUR") are NOT falsely rejected.
    - Never blindly rewrites or search-and-replaces symbols in AI prose; callers
      discard the misleading explanation and serve the deterministic calculator summary.
    - Does NOT claim to verify all numeric accuracy or semantic prose claims (Phase 5.2).
    """
    if not explanation_text or not explanation_text.strip():
        return CurrencySafeguardResult(is_consistent=True)

    output_markers = extract_currency_markers_from_text(explanation_text, numeric_only=True)
    if not output_markers:
        # Currency-neutral prose is always compatible with any CurrencyContext.
        return CurrencySafeguardResult(is_consistent=True)

    sorted_out = tuple(sorted(output_markers))

    # 1. Currency-neutral calculation must NEVER display an invented currency on numbers.
    if currency_context.resolution_status == CurrencyResolutionStatus.UNSPECIFIED:
        return CurrencySafeguardResult(
            is_consistent=False,
            reason=(
                f"Calculation inputs were currency-neutral, but the AI explanation attached "
                f"currency marker(s) {list(sorted_out)} to monetary amounts."
            ),
            detected_output_markers=sorted_out,
        )

    # 2. Ambiguous dollar (`$` / "dollars"): compatible with `$` only (reject INR/₹, EUR, GBP, etc.,
    #    and reject unstated assumption of a specific non-requested ISO code if mixed with another).
    if currency_context.resolution_status == CurrencyResolutionStatus.AMBIGUOUS_SYMBOL:
        if "AMBIGUOUS_DOLLAR" in currency_context.detected_markers:
            # Allow bare `$` (`AMBIGUOUS_DOLLAR`); reject any non-dollar currency (e.g., `INR`/`₹`)
            # and reject multiple mixed markers!
            non_dollar = output_markers - {"AMBIGUOUS_DOLLAR"} - _DOLLAR_ISO_CODES
            if non_dollar:
                return CurrencySafeguardResult(
                    is_consistent=False,
                    reason=(
                        f"User inputs used '$', but the AI explanation rendered monetary amounts "
                        f"in incompatible currency {sorted(non_dollar)}."
                    ),
                    detected_output_markers=sorted_out,
                )
            if len(output_markers - {"AMBIGUOUS_DOLLAR"}) > 1:
                return CurrencySafeguardResult(
                    is_consistent=False,
                    reason=(
                        f"AI explanation mixed multiple dollar currencies {list(sorted_out)} "
                        "for an ambiguous '$' calculation."
                    ),
                    detected_output_markers=sorted_out,
                )
            return CurrencySafeguardResult(
                is_consistent=True, detected_output_markers=sorted_out
            )

        if "AMBIGUOUS_YEN" in currency_context.detected_markers:
            non_yen = output_markers - {"AMBIGUOUS_YEN"} - _YEN_YUAN_ISO_CODES
            if non_yen:
                return CurrencySafeguardResult(
                    is_consistent=False,
                    reason=(
                        f"User inputs used '¥', but the AI explanation rendered monetary amounts "
                        f"in incompatible currency {sorted(non_yen)}."
                    ),
                    detected_output_markers=sorted_out,
                )
            return CurrencySafeguardResult(
                is_consistent=True, detected_output_markers=sorted_out
            )

    # 3. Explicitly resolved ISO currency (e.g., USD, INR, CAD, AUD, EUR, GBP, JPY, KWD, BHD):
    if currency_context.is_resolved and currency_context.code:
        expected_code = currency_context.code
        allowed_markers: set[str] = {expected_code}
        # Allow bare `$` when expected currency is a dollar currency (`USD`, `CAD`, `AUD`),
        # and bare `¥` when expected currency is `JPY` or `CNY`, ONLY if no conflicting code appears.
        if expected_code in _DOLLAR_ISO_CODES:
            allowed_markers.add("AMBIGUOUS_DOLLAR")
        elif expected_code in _YEN_YUAN_ISO_CODES:
            allowed_markers.add("AMBIGUOUS_YEN")

        incompatible = output_markers - allowed_markers
        if incompatible:
            return CurrencySafeguardResult(
                is_consistent=False,
                reason=(
                    f"Calculation currency is {expected_code}, but the AI explanation rendered "
                    f"monetary amounts using incompatible currency marker(s) {sorted(incompatible)}."
                ),
                detected_output_markers=sorted_out,
            )

    return CurrencySafeguardResult(is_consistent=True, detected_output_markers=sorted_out)
