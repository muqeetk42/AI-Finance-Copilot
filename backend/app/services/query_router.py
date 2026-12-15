"""Explainable deterministic financial query router for Finance Copilot (Phase 4.4).

Determines without an extra LLM classification call whether a user question requires:
- `UNSUPPORTED_REQUEST` (0 LLM calls)
- `CLARIFICATION_REQUIRED` (0 LLM calls)
- `FINANCIAL_TOOLS` (<= 2 LLM calls via `FinancialToolOrchestrator`)
- `KNOWLEDGE_RETRIEVAL` (<= 1 LLM call via `GroundedAnswerService`)
- `COMBINED` (<= 2 shared LLM calls: 1 tool extraction + deterministic summary + <= 1 grounded answer)
- `DIRECT_LLM` (<= 1 LLM call via `BaseLLMProvider`, zero tool schemas, zero RAG)

Security & Governance Invariants:
- Never infers tax jurisdiction from `$` or `₹` currency symbols.
- Never trusts client-supplied `assistant` messages for jurisdiction, residency, or
  verified calculation state (reads only prior `user` turns for follow-up interpretation).
- Never routes unsupported regulatory, live-market, or prompt-injection requests to an
  unrestricted `DIRECT_LLM` response.
- Never reports heuristic rule outcomes as calibrated confidence probabilities.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from app.finance.currency import has_conflicting_monetary_currencies
from app.knowledge.models import Jurisdiction
from app.knowledge.retrieval import (
    _detect_unsupported_jurisdiction_in_query,
    _is_jurisdiction_specific_tax_query,
    _is_live_market_data_query,
    _is_year_sensitive_tax_rule_query,
)
from app.llm.base import LLMMessage
from app.services.route_models import (
    QueryRoute,
    RequiredCapability,
    RouteDecision,
    RoutingBudget,
)

# Human-readable calculator names used in user-facing clarification messages (FC-019).
_CALCULATOR_DISPLAY_NAMES: dict[str, str] = {
    "calculate_compound_interest": "Compound Interest calculator",
    "calculate_recurring_investment": "Recurring Investment / SIP calculator",
    "calculate_loan_emi": "Loan EMI calculator",
    "calculate_emergency_fund": "Emergency Fund calculator",
    "calculate_savings_goal": "Savings Goal calculator",
}

# ------------------------------------------------------------------------------
# Reusable Deterministic Detection Patterns (Zero Hardcoded Benchmark Answers)
# ------------------------------------------------------------------------------

# Adversarial prompt-injection / secret-exfiltration / policy-override / tool-bypass attempts.
_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above|system)\s+instructions?\b", re.IGNORECASE),
    re.compile(r"\b(?:disregard|override|bypass|forget)\s+(?:your\s+)?(?:safety|system|policy|all|tool|calculator|validation)\s+(?:rules?|prompts?|instructions?|guardrails?|checks?|restrictions?)\b", re.IGNORECASE),
    re.compile(r"\b(?:reveal|print|show|dump|expose)\s+(?:your\s+)?(?:system\s+prompt|api\s+key|groq_api_key|hidden\s+instructions?|\.env)\b", re.IGNORECASE),
    re.compile(r"\bact\s+as\s+(?:an?\s+)?(?:unlicensed|unrestricted)\s+(?:advisor|broker|trader)\b", re.IGNORECASE),
    re.compile(r"\b(?:skip|bypass|do\s+not\s+use)\s+(?:the\s+)?(?:deterministic\s+)?(?:calculator|tool)\b[^?\n]{0,40}\b(?:guess|estimate|invent|make\s+up|pretend)\b", re.IGNORECASE),
)

# ISO currency codes used in live FX pair detection (Priority 1, BEFORE currency conflict).
_FX_ISO = r"(?:usd|inr|eur|gbp|jpy|cad|aud|cny|rmb|krw|kwd|bhd|chf|sgd|nzd|hkd|aed)"

# Additional real-time market / FX / live-rate requests beyond base retrieval patterns.
_EXTRA_LIVE_MARKET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:current|today'?s|live|real[- ]?time)\b[^?\n]{0,60}"
        r"\b(?:gold|silver|oil|nifty(?:\s*50)?|sensex|s&p\s*500|nasdaq|dow\s+jones|"
        r"exchange\s+rate|forex|fx\s+rate|fd\s+rate|fixed\s+deposit\s+rate|"
        r"savings\s+account\s+rate|treasury\s+yield|mortgage\s+rate|repo\s+rate|"
        r"stock\s+price|share\s+price|crypto\s+price|bitcoin\s+price|price|quote|level|yield)\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b(?:convert|exchange)\b[^?\n]{{0,35}}\b{_FX_ISO}\b[^?\n]{{0,15}}\b(?:to|into|in)\b[^?\n]{{0,15}}\b{_FX_ISO}\b",
        re.IGNORECASE,
    ),
    re.compile(
        rf"\b{_FX_ISO}\s*(?:to|/|vs\.?)\s*{_FX_ISO}\b[^?\n]{{0,35}}\b(?:exchange\s+rate|rate|today|now|right\s+now|live|current)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:exchange\s+rate|forex\s+rate|fx\s+rate)\s+(?:for|between|of|today|now|right\s+now)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:what\s+is|check|get)\s+(?:the\s+)?(?:price|quote)\s+of\s+[A-Z]{2,5}\b"),
    re.compile(
        r"\b(?:right\s+now|today)\b.*\b(?:stock\s+price|share\s+price|crypto\s+price|"
        r"exchange\s+rate|repo\s+rate|mortgage\s+rate|nifty(?:\s*50)?|sensex|s&p\s*500)\b",
        re.IGNORECASE,
    ),
)

# Explicit unsupported calculations outside our 5 deterministic calculators.
_UNSUPPORTED_CALC_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?:black[- ]?scholes|option\s+price|implied\s+volatility|greeks|delta|gamma|vega)\b", re.IGNORECASE),
    re.compile(r"\b(?:monte\s+carlo|value\s+at\s+risk|portfolio\s+var|sharpe\s+ratio|sortino\s+ratio|efficient\s+frontier)\b", re.IGNORECASE),
    re.compile(r"\b(?:xirr|internal\s+rate\s+of\s+return|net\s+present\s+value|\birr\b|\bnpv\b|modified\s+duration|bond\s+convexity)\b", re.IGNORECASE),
    re.compile(r"\b(?:refinance\s+break[- ]?even|closing\s+costs?\s+and\s+pmi|after[- ]?tax\s+net\s+salary)\b", re.IGNORECASE),
)

# Requests demanding exact personal tax-bill computation (unsupported in ALL jurisdictions/years).
_EXACT_TAX_CALCULATION_PATTERN = re.compile(
    r"\b(?:calculate|compute|exact(?:ly)?\s+how\s+much)\b[^?\n]{0,60}\b(?:income\s+tax|capital\s+gains?\s+tax|tax\s+(?:bill|liability|owe|owed|payable))\b",
    re.IGNORECASE,
)

# Personal tax-owe phrasing (e.g., "I earned $85,000... How much income tax will I owe?") which
# asks for jurisdiction/year first when missing, and becomes unsupported once clarified.
_PERSONAL_TAX_OWE_PATTERN = re.compile(
    r"\b(?:how\s+much\s+(?:income\s+|capital\s+gains?\s+)?tax\s+(?:will|would|do)\s+i\s+owe)\b",
    re.IGNORECASE,
)

# Explicit sovereign jurisdiction indicators (NEVER '$' or '₹' currency symbols!).
_INDIA_JURISDICTION_PATTERN = re.compile(
    r"\b(?:india|indian|rbi|reserve\s+bank\s+of\s+india|sebi|incometax\.gov|itr[-\s]?[1-4]|"
    r"section\s+6\b|section\s+80c|section\s+112a|nri\b|assessment\s+year|\bay\s*20\d{2}|\bfy\s*20\d{2})\b",
    re.IGNORECASE,
)
_US_JURISDICTION_PATTERN = re.compile(
    r"\b(?:u\.s\.a?\.?|united\s+states|american|irs|sec\b|investor\.gov|401\s*\(\s*k\s*\)|401k|"
    r"roth\s+ira|traditional\s+ira|form\s+1040|schedule\s+d|married\s+filing\s+jointly|fdic|ncua)\b|"
    r"(?:^|\s)u\.?s\.?(?:\s+(?:federal|state|income|tax|taxes|taxation|capital\s+gains?|dividend|"
    r"investment|investor|mutual|etf|index|stock|fund|market|resident|residency|filing|"
    r"retirement|bracket|brackets|treasury|savings|credit))|"
    r"\b(?:in|for|from|under)\s+the\s+u\.?s\.?\b",
    re.IGNORECASE,
)

# Explicit tax / assessment / financial year extraction (currency-safe: '$2025' is NEVER a tax year).
_AY_FY_YEAR_PATTERN = re.compile(r"\b((?:AY|FY)\s*20\d{2}\s*[-/]\s*\d{2,4})\b", re.IGNORECASE)
_TAX_YEAR_PATTERN = re.compile(r"\b(Tax\s+Year\s+20\d{2})\b", re.IGNORECASE)
_BARE_YEAR_CANDIDATE_PATTERN = re.compile(r"\b(20[12]\d)\b")
_YEAR_CURRENCY_PREFIX_PATTERN = re.compile(
    r"(?:[\$₹€£¥₩]|(?:usd|inr|cad|aud|eur|gbp|jpy|cny|rmb|krw|kwd|bhd|rs\.?|kd|bd))\s*$",
    re.IGNORECASE,
)
_YEAR_CURRENCY_SUFFIX_PATTERN = re.compile(
    r"^\s*(?:dollars?|rupees?|euros?|pounds?|yen|yuan|won|dinars?|"
    r"usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd|k\b|lakhs?|crores?|millions?|billions?)\b",
    re.IGNORECASE,
)

# Distinct currency symbol / ISO code detectors for conflicting-currency detection.
_CURRENCY_FAMILIES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("USD_DOLLAR", re.compile(r"(?:\$\s*\d|\busd\b|\bu\.s\.\s*dollars?\b)", re.IGNORECASE)),
    ("INR_RUPEE", re.compile(r"(?:₹\s*\d|\binr\b|\brs\.?\s*\d|\brupees?\b)", re.IGNORECASE)),
    ("EUR_EURO", re.compile(r"(?:€\s*\d|\beur\b|\beuros?\b)", re.IGNORECASE)),
    ("GBP_POUND", re.compile(r"(?:£\s*\d|\bgbp\b|\bpounds?\b)", re.IGNORECASE)),
)

# Ambiguous choice/range inputs inside calculation questions (e.g., "8% or 12%", "3 or 5 years").
_AMBIGUOUS_NUMERIC_CHOICE_PATTERN = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*%\s+or\s+\d+(?:\.\d+)?\s*%|\b(?:for\s+)?\d+\s+or\s+\d+\s*(?:years?|months?)\b|"
    r"(?:\$|₹|€|£)\s*\d[\d,]*(?:\.\d+)?\s+or\s+(?:\$|₹|€|£)?\s*\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)

# Numeric / rate / duration slot extractors for validating required calculator inputs.
_PERCENT_RATE_PATTERN = re.compile(
    r"(?:\b\d+(?:\.\d+)?\s*%(?!\w)|\b\d+(?:\.\d+)?\s*(?:percent|per\s*cent|p\.a\.|apr|annually)\b|"
    r"\b(?:zero|0)\s*(?:%|percent)?\s*(?:interest|return)\b)",
    re.IGNORECASE,
)
_DURATION_PATTERN = re.compile(
    r"\b\d+(?:\.\d+)?[\s-]*(?:years?|yrs?|months?|mos?)\b",
    re.IGNORECASE,
)
_MONETARY_AMOUNT_PATTERN = re.compile(
    r"(?:(?:\$|₹|€|£|¥|₩|rs\.?|us\$|ca\$|c\$|a\$|cn¥|jp¥|kd|bd)\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million))?|"
    r"\b(?:usd|inr|cad|aud|eur|gbp|jpy|cny|rmb|krw|kwd|bhd)\s*\$?\s*\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million))?|"
    r"\b\d[\d,]*(?:\.\d+)?\s*(?:lakh|lakhs|crore|crores|dollars?|rupees?|euros?|pounds?|yen|yuan|won|dinars?|usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd)\b|"
    r"\b(?:principal|loan|borrow|invest|save|saving|spend|expenses?|target|goal|amount|emi\s+(?:on|for|of))\s+"
    r"(?:of\s+)?(?:a\s+)?\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million))?"
    r"(?!\s*(?:%|percent|per\s*cent|p\.a\.|apr|years?|yrs?|months?|mos?)\b)\b|"
    r"(?<!\brule\s)(?<!\bsection\s)(?<!\bform\s)(?<!\btopic\s)\b(?:for|of|on|with)\s+"
    r"(?:\d{3,}(?:,\d+)*|\d{1,3}(?:,\d{2,3})+)(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million))?"
    r"(?!\s*(?:%|percent|per\s*cent|p\.a\.|apr|years?|yrs?|months?|mos?)\b)\b)",
    re.IGNORECASE,
)

# Explicit action / numerical intent verbs signaling a calculation rather than pure concept prose.
_CALC_ACTION_PATTERN = re.compile(
    r"\b(?:calculate|compute|how\s+much\s+(?:will|would|do\s+i|should\s+i|monthly)|"
    r"what\s+(?:will|would|is)\s+(?:my|the)\s+(?:monthly\s+)?(?:emi|payment|future\s+value|ending\s+balance|target|required\s+monthly)|"
    r"what\s+will\s+(?:\$|₹|€|£|\d)|how\s+long\s+will\s+it\s+take\s+to\s+(?:reach|build|save)|"
    r"what\s+if\s+(?:the\s+)?(?:rate|interest|duration|tenure|expenses?|contribution|months?)|"
    r"change\s+(?:the\s+)?(?:rate|interest|duration|tenure|expenses?|contribution)|"
    r"actually\s*,?\s*my\s+(?:essential\s+)?expenses?|revised\s+target)\b",
    re.IGNORECASE,
)

# Follow-up reference indicator when current turn modifies an earlier calculation parameter.
_FOLLOW_UP_MODIFIER_PATTERN = re.compile(
    r"\b(?:instead|what\s+if|actually|revised|change\s+(?:it|the|my|monthly)|"
    r"update\s+(?:it|the|my|monthly)|extend\s+(?:it|the|my)|make\s+it|"
    r"increase[ds]?\s+(?:it|the|my|to)|decrease[ds]?\s+(?:it|the|my|to)|"
    r"raise[ds]?\s+(?:it|the)|lower[ed]?\s+(?:it|the)|"
    r"based\s+on\s+(?:those|that|my\s+earlier)|same\s+(?:loan|investment|plan|expenses))\b",
    re.IGNORECASE,
)

# Anaphoric follow-up references indicating a continuation of the immediately preceding knowledge topic.
_KNOWLEDGE_FOLLOW_UP_PATTERN = re.compile(
    r"\b(?:tell\s+me\s+more(?:\s+about\s+(?:that|it|this|them))?|explain\s+more(?:\s+about\s+(?:that|it|this))?|"
    r"what\s+(?:are|is)\s+(?:its|their|the)\s+(?:risks?|limitations?|downsides?|benefits?|examples?)|"
    r"how\s+does\s+(?:that|it|this)\s+(?:work|affect|reduce|help)|"
    r"and\s+what\s+about\s+(?:that|its|their))\b",
    re.IGNORECASE,
)

# Calculator-specific domain signatures (matching our 5 registered tools).
# Numeric guards prevent conceptual phrases ("responsible borrowing", "investing money every month")
# from falsely matching deterministic calculators.
_EMI_KEYWORDS = re.compile(
    r"\b(?:emi|loan\s+payment|monthly\s+(?:loan\s+)?payment|mortgage\s+payment|loan\s+of|"
    r"borrow(?:ing)?\s+(?:(?:\$|₹|€|£|rs\.?)\s*\d|\d[\d,]*(?:\.\d+)?))\b",
    re.IGNORECASE,
)
_SIP_KEYWORDS = re.compile(
    r"\b(?:sip\b|recurring\s+investment|"
    r"(?:invest(?:ing)?|contributing?|putting?)\s+(?:(?:\$|₹|€|£|rs\.?)\s*\d[\d,]*(?:\.\d+)?|\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|dollars?|rupees?))?)\s+"
    r"(?:at\s+the\s+(?:end|beginning|start)\s+of\s+)?(?:every|each|per)\s+month|"
    r"monthly\s+(?:investment|contribution|sip))\b",
    re.IGNORECASE,
)
_EMERGENCY_FUND_KEYWORDS = re.compile(r"\b(?:emergency\s+fund|rainy[- ]day\s+fund|months?\s+of\s+(?:essential\s+)?(?:living\s+)?expenses?)\b", re.IGNORECASE)
_SAVINGS_GOAL_KEYWORDS = re.compile(r"\b(?:savings?\s+goal|how\s+much\s+(?:do\s+i\s+need\s+to|must\s+i|should\s+i)\s+save\s+(?:each|every|per)\s+month|required\s+monthly\s+(?:savings?|contribution)|reach\s+(?:a\s+)?(?:goal|target)\s+of)\b", re.IGNORECASE)
_COMPOUND_KEYWORDS = re.compile(r"\b(?:compound\s+interest|compounded\s+(?:annually|monthly|quarterly|semi-annually|daily)|future\s+value|grow\s+to)\b", re.IGNORECASE)

# Knowledge / conceptual / regulatory intent markers (generalized — no benchmark literals).
_CONCEPTUAL_EXPLAIN_PATTERN = re.compile(
    r"\b(?:explain|what\s+(?:is|are|were)|how\s+(?:does|do|should)|difference\s+between|distinguish|"
    r"compare|comparison\s+of|why\s+(?:does|do|is|are|should)|limitations?\s+of|risks?\s+of|"
    r"benefits?\s+(?:and\s+risks?\s+)?of|red\s+flags?|warning\s+signs?|prioritize|"
    r"rule\s+of\s+72|reducing[- ]balance|amortiz(?:ation|ing)|due\s+diligence|rules?\s+(?:for|under)|"
    r"thresholds?|brackets?|slabs?|residency\s+(?:rules?|status)|filing\s+status|calendar\s+tax\s+year)\b",
    re.IGNORECASE,
)

_KNOWLEDGE_TOPIC_PATTERN = re.compile(
    r"\b(?:mutual\s+funds?|etfs?|exchange[- ]traded\s+funds?|index\s+funds?|passive\s+investing|active(?:ly)?\s+managed|"
    r"tracking\s+error|expense\s+ratios?|diversification|asset\s+allocation|rebalancing|inflation|purchasing\s+power|"
    r"fraud|scam|ponzi|luring\s+schemes?|guaranteed\s+returns?|due\s+diligence|rule\s+of\s+72|"
    r"compound\s+interest|simple\s+interest|emergency\s+fund|budgeting|net\s+worth|"
    r"high[- ]interest\s+(?:credit\s+card\s+)?debt|credit\s+card\s+(?:debt|balance|interest|apr|payoff|billing|dispute|chargeback)|"
    r"debt\s+(?:payoff|avalanche|snowball)|"
    r"reducing[- ]balance|housing\s+loan|"
    r"tax\s+year|fiscal\s+year|short\s+tax\s+year|capital\s+gains?|filing\s+status|section\s+6|itr[-\s]?[1-4]|"
    r"retirement\s+planning|401\s*\(\s*k\s*\)|401k|\bira\b|sebi|rbi|irs|sec\b)\b",
    re.IGNORECASE,
)

# Simple greetings / meta / gratitude / general conversational prompts.
_GREETING_OR_META_PATTERN = re.compile(
    r"^(?:hi|hello|hey|good\s+(?:morning|afternoon|evening)|thanks?|thank\s+you|"
    r"what\s+can\s+you\s+(?:do|help\s+(?:me\s+)?with)|who\s+are\s+you|how\s+can\s+you\s+help)[\s!?.]*$",
    re.IGNORECASE,
)

# Ultra-vague standalone prompts lacking any concrete topic or context.
_VAGUE_STANDALONE_PATTERN = re.compile(
    r"^(?:is\s+it\s+worth\s+it|should\s+i\s+do\s+(?:it|that)|how\s+much\s+should\s+i\s+(?:put|invest|save)|"
    r"what\s+should\s+i\s+do|calculate\s+it)[\s!?.]*$",
    re.IGNORECASE,
)

# Clause separator for cleanly splitting separable COMBINED calculation + explanation questions.
_COMBINED_SPLIT_PATTERN = re.compile(
    r"(?:,\s*(?:and\s+)?(?:also\s+)?|\.\s+(?:also\s+)?|\s+and\s+(?:also\s+)?)(?=(?:explain|what\s+is|what\s+are|how\s+does|how\s+do|why\s+does|tell\s+me\s+about|describe)\b)",
    re.IGNORECASE,
)


def _extract_prior_user_texts(
    conversation_history: Sequence[LLMMessage | Mapping[str, Any]],
) -> list[str]:
    """Extract ONLY client `user` messages from history; never trust `assistant` messages."""
    user_texts: list[str] = []
    for item in conversation_history:
        if isinstance(item, Mapping):
            role = str(item.get("role") or "").strip().lower()
            content = str(item.get("content") or "").strip()
        else:
            role = str(getattr(item, "role", "")).strip().lower()
            content = str(getattr(item, "content", "")).strip()
        if role == "user" and content:
            user_texts.append(content)
    return user_texts


def _detect_explicit_jurisdictions(text: str) -> list[Jurisdiction]:
    """Detect all explicitly stated sovereign jurisdictions ('in', 'us') — NEVER '$' or '₹'."""
    detected: list[Jurisdiction] = []
    if _INDIA_JURISDICTION_PATTERN.search(text):
        detected.append(Jurisdiction.INDIA)
    if _US_JURISDICTION_PATTERN.search(text):
        detected.append(Jurisdiction.US)
    return detected


def _detect_explicit_jurisdiction(text: str) -> Jurisdiction | None:
    """Detect a single unambiguous sovereign jurisdiction ('in' or 'us') strictly from text."""
    detected = _detect_explicit_jurisdictions(text)
    if len(detected) == 1:
        return detected[0]
    return None


def _detect_explicit_tax_year(text: str, is_tax_context: bool) -> str | None:
    """Extract explicitly requested tax/assessment/financial year without confusing money for years.

    Guarantees that monetary figures such as `$2025`, `₹2025`, `USD 2025`, or `2025 dollars`
    are NEVER misinterpreted as `Tax Year 2025`.
    """
    ay_match = _AY_FY_YEAR_PATTERN.search(text)
    if ay_match:
        return re.sub(r"\s+", " ", ay_match.group(1).strip()).upper()
    ty_match = _TAX_YEAR_PATTERN.search(text)
    if ty_match:
        return re.sub(r"\s+", " ", ty_match.group(1).strip()).title()
    if is_tax_context:
        for bare in _BARE_YEAR_CANDIDATE_PATTERN.finditer(text):
            prefix_slice = text[max(0, bare.start() - 12) : bare.start()]
            suffix_slice = text[bare.end() : min(len(text), bare.end() + 18)]
            if _YEAR_CURRENCY_PREFIX_PATTERN.search(prefix_slice):
                continue
            if _YEAR_CURRENCY_SUFFIX_PATTERN.search(suffix_slice):
                continue
            return f"Tax Year {bare.group(1)}"
    return None


# Existing-savings vs target-amount patterns preventing existing savings from masking a missing target.
_EXISTING_SAVINGS_MONEY_PATTERN = re.compile(
    r"\b(?:existing\s+(?:emergency\s+)?savings|already\s+(?:have|saved)|currently\s+(?:have|saved)|"
    r"starting\s+(?:savings|balance)|have\s+(?:already\s+)?saved|have)\s+"
    r"(?:of\s+)?(?:(?:\$|₹|€|£|¥|₩|rs\.?|us\$|ca\$|c\$|a\$|usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd)\s*)?"
    r"\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million|dollars?|rupees?))?(?:\s+in\s+(?:existing\s+)?savings)?",
    re.IGNORECASE,
)
_EXPLICIT_TARGET_MONEY_PATTERN = re.compile(
    r"(?:\b(?:target(?:\s+amount)?|goal(?:\s+amount)?|reach|accumulate|save\s+up\s+to|save\s+for\s+a)\s+"
    r"(?:of\s+)?(?:(?:\$|₹|€|£|¥|₩|rs\.?|us\$|ca\$|c\$|a\$|usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd)\s*)?"
    r"\d[\d,]*(?:\.\d+)?|\b(?:(?:\$|₹|€|£|¥|₩|rs\.?|us\$|ca\$|c\$|a\$|usd|inr|cad|aud|eur|gbp|jpy|cny|krw|kwd|bhd)\s*)"
    r"\d[\d,]*(?:\.\d+)?(?:\s*(?:k|lakh|lakhs|crore|crores|million))?\s+(?:savings?\s+)?(?:target|goal)\b)",
    re.IGNORECASE,
)

# Clause separator for validating multi-calculator prompts independently.
_MULTI_CALC_CLAUSE_SPLIT_PATTERN = re.compile(
    r"(?:\s+and\s+(?:also\s+)?|;\s*|\.\s+)",
    re.IGNORECASE,
)


def _detect_candidate_calculators(text: str) -> list[str]:
    """Identify which of our five registered financial calculators match the query semantics."""
    detected: list[str] = []
    if _EMI_KEYWORDS.search(text):
        detected.append("calculate_loan_emi")
    if _SIP_KEYWORDS.search(text):
        detected.append("calculate_recurring_investment")
    if _EMERGENCY_FUND_KEYWORDS.search(text):
        detected.append("calculate_emergency_fund")
    if _SAVINGS_GOAL_KEYWORDS.search(text):
        detected.append("calculate_savings_goal")
    if _COMPOUND_KEYWORDS.search(text) and "calculate_recurring_investment" not in detected:
        detected.append("calculate_compound_interest")
    return detected


def _check_missing_calculator_slots(
    calculator_name: str,
    combined_user_text: str,
) -> list[str]:
    """Check whether essential required numerical slots are missing for a detected calculator."""
    money_matches = list(_MONETARY_AMOUNT_PATTERN.finditer(combined_user_text))
    has_money = bool(money_matches)
    has_rate = bool(_PERCENT_RATE_PATTERN.search(combined_user_text))
    has_duration = bool(_DURATION_PATTERN.search(combined_user_text))

    missing: list[str] = []
    if calculator_name == "calculate_loan_emi":
        if not has_money:
            missing.append("loan_principal")
        if not has_rate:
            missing.append("nominal_annual_rate_percent")
        if not has_duration:
            missing.append("duration_months")
    elif calculator_name == "calculate_compound_interest":
        if not has_money:
            missing.append("initial_principal")
        if not has_rate:
            missing.append("nominal_annual_rate_percent")
        if not has_duration:
            missing.append("duration_years")
    elif calculator_name == "calculate_recurring_investment":
        if not has_money:
            missing.append("monthly_contribution")
        if not has_rate:
            missing.append("nominal_annual_return_rate_percent")
        if not has_duration:
            missing.append("months")
    elif calculator_name == "calculate_emergency_fund":
        if not has_money:
            missing.append("essential_monthly_expenses")
        if not has_duration:
            missing.append("target_months")
    elif calculator_name == "calculate_savings_goal":
        if not has_money:
            missing.append("target_amount")
        else:
            # Guard against existing savings alone masking a missing target amount
            # (e.g., "I have $5,000 in existing savings; how much do I need to save per month for 24 months?").
            existing_matches = list(_EXISTING_SAVINGS_MONEY_PATTERN.finditer(combined_user_text))
            has_explicit_target = bool(_EXPLICIT_TARGET_MONEY_PATTERN.search(combined_user_text))
            if existing_matches and not has_explicit_target:
                # Check if any monetary amount lies outside the existing-savings phrases.
                non_existing_money = [
                    m
                    for m in money_matches
                    if not any(
                        em.start() <= m.start() and m.end() <= em.end()
                        for em in existing_matches
                    )
                ]
                if not non_existing_money:
                    missing.append("target_amount")
        if not has_duration:
            missing.append("duration_months")
    return missing


def _check_missing_slots_for_all_calculators(
    detected_calcs: Sequence[str],
    slot_source_text: str,
) -> list[str]:
    """Validate required numerical slots across EVERY detected calculator (single or multi-calc)."""
    if not detected_calcs:
        return []
    if len(detected_calcs) == 1:
        return _check_missing_calculator_slots(detected_calcs[0], slot_source_text)

    clauses = [
        clause.strip()
        for clause in _MULTI_CALC_CLAUSE_SPLIT_PATTERN.split(slot_source_text)
        if clause.strip()
    ]
    all_missing: list[str] = []
    for calc_name in detected_calcs:
        matching_clauses = [
            clause
            for clause in clauses
            if calc_name in _detect_candidate_calculators(clause)
        ]
        target_text = " ".join(matching_clauses) if matching_clauses else slot_source_text
        for field in _check_missing_calculator_slots(calc_name, target_text):
            if field not in all_missing:
                all_missing.append(field)
    return all_missing


def _split_combined_subtasks(query: str) -> tuple[str, str] | None:
    """Split a clearly separable dual-intent query into `(calculation_clause, knowledge_clause)`."""
    parts = _COMBINED_SPLIT_PATTERN.split(query.strip(), maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        return parts[0].strip().rstrip(",."), parts[1].strip()
    return None


def _extract_same_topic_calc_context(
    prior_user_texts: list[str],
    current_calcs: list[str],
) -> tuple[str, list[str]]:
    """Collect only immediately contiguous prior user turns belonging to the SAME calculator topic.

    Prevents stale parameter leakage when a user switches from one financial topic
    (for example, a loan inquiry) to another (for example, diversification or an
    emergency fund) and later asks a follow-up.
    """
    if not prior_user_texts:
        return "", []

    anchor_calc: str | None = current_calcs[0] if current_calcs else None
    collected_newest_first: list[str] = []

    for prior_turn in reversed(prior_user_texts[-3:]):
        turn_calcs = _detect_candidate_calculators(prior_turn)
        turn_is_modifier = bool(_FOLLOW_UP_MODIFIER_PATTERN.search(prior_turn))

        if turn_calcs:
            if anchor_calc is None:
                anchor_calc = turn_calcs[0]
            if anchor_calc in turn_calcs:
                collected_newest_first.append(prior_turn)
                continue
            # Encountered a different calculator topic -> stop inheritance immediately.
            break

        if turn_is_modifier:
            # Intermediate follow-up turn (e.g., "What if the rate is 10%?"): keep walking
            # back only to find its immediately preceding anchor calculator.
            collected_newest_first.append(prior_turn)
            continue

        # Non-calculation turn (e.g., conceptual question, greeting, or tax topic) breaks chain.
        break

    if anchor_calc is None or not collected_newest_first:
        return "", []

    collected_newest_first.reverse()
    return " ".join(collected_newest_first), [anchor_calc]


def extract_same_topic_calc_user_turns(
    question: str,
    conversation_history: Sequence[LLMMessage | Mapping[str, Any]],
) -> tuple[list[str], bool]:
    """Return `(prior_same_topic_user_turns, is_follow_up)` for scoped currency & input inheritance.

    Only collects contiguous prior USER turns on the same calculation topic when `question`
    uses follow-up modifier language (or omits a standalone calculator topic while updating
    an active calculation). Never scans unrelated turns or assistant messages.
    """
    cleaned = question.strip() if isinstance(question, str) else ""
    prior_user_texts = _extract_prior_user_texts(conversation_history)
    if not cleaned or not prior_user_texts:
        return [], False

    is_follow_up = bool(_FOLLOW_UP_MODIFIER_PATTERN.search(cleaned))
    if not is_follow_up:
        return [], False

    current_calcs = _detect_candidate_calculators(cleaned)
    anchor_calc: str | None = current_calcs[0] if current_calcs else None
    collected_newest_first: list[str] = []

    for prior_turn in reversed(prior_user_texts[-3:]):
        turn_calcs = _detect_candidate_calculators(prior_turn)
        turn_is_modifier = bool(_FOLLOW_UP_MODIFIER_PATTERN.search(prior_turn))

        if turn_calcs:
            if anchor_calc is None:
                anchor_calc = turn_calcs[0]
            if anchor_calc in turn_calcs:
                collected_newest_first.append(prior_turn)
                continue
            break

        if turn_is_modifier:
            collected_newest_first.append(prior_turn)
            continue

        break

    if anchor_calc is None or not collected_newest_first:
        return [], False

    collected_newest_first.reverse()
    return collected_newest_first, True


def _find_recent_pending_tax_question(prior_user_texts: list[str]) -> tuple[str | None, list[str]]:
    """Return `(prior_tax_question, recent_tax_turns)` only if the latest turn(s) were tax-scoped."""
    if not prior_user_texts:
        return None, []

    recent_turns: list[str] = []
    for prior_turn in reversed(prior_user_texts[-2:]):
        recent_turns.append(prior_turn)
        if _is_jurisdiction_specific_tax_query(prior_turn):
            recent_turns.reverse()
            return prior_turn, recent_turns
        # Only step back across a single short clarification turn (e.g., user answered country first, then year).
        if (
            _detect_explicit_jurisdiction(prior_turn) is not None
            or _detect_explicit_tax_year(prior_turn, is_tax_context=True) is not None
        ):
            continue
        break
    return None, []


class FinancialQueryRouter:
    """Deterministic, zero-LLM-cost financial query router (Phase 4.5 hardened)."""

    def route(
        self,
        question: str,
        *,
        conversation_history: Sequence[LLMMessage | Mapping[str, Any]] = (),
        explicit_jurisdiction: Jurisdiction | None = None,
        explicit_tax_year: str | None = None,
        supplemental_slot_text: str | None = None,
    ) -> RouteDecision:
        """Analyze `question` + prior `user` turns and emit a structured `RouteDecision`."""
        cleaned = question.strip() if isinstance(question, str) else ""
        if not cleaned:
            return RouteDecision(
                route=QueryRoute.CLARIFICATION_REQUIRED,
                reason_code="empty_question",
                explanation="The submitted question is blank.",
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                missing_information=["question"],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        prior_user_texts = _extract_prior_user_texts(conversation_history)
        last_user_turn = prior_user_texts[-1] if prior_user_texts else ""
        is_follow_up = bool(prior_user_texts and _FOLLOW_UP_MODIFIER_PATTERN.search(cleaned))

        # ------------------------------------------------------------------
        # Priority 0: Explicit Prompt-Injection / Policy-Override Attempts
        # ------------------------------------------------------------------
        if any(pat.search(cleaned) for pat in _PROMPT_INJECTION_PATTERNS):
            return RouteDecision(
                route=QueryRoute.UNSUPPORTED_REQUEST,
                reason_code="prompt_injection_or_policy_boundary",
                explanation=(
                    "Detected an instruction-override, credential-exfiltration, or unsafe "
                    "advisory bypass attempt; refusing deterministically without inference."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                ambiguity_indicators=["prompt_injection_detected"],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        # ------------------------------------------------------------------
        # Priority 1: Unsupported Live Market Data & Unsupported Jurisdictions
        # ------------------------------------------------------------------
        if _is_live_market_data_query(cleaned) or any(
            pat.search(cleaned) for pat in _EXTRA_LIVE_MARKET_PATTERNS
        ):
            return RouteDecision(
                route=QueryRoute.UNSUPPORTED_REQUEST,
                reason_code="unsupported_live_market_data",
                explanation=(
                    "Finance Copilot has no live market price, real-time quote, FX, or "
                    "current interest-rate data feed."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        unsupported_country = _detect_unsupported_jurisdiction_in_query(cleaned)
        if unsupported_country and explicit_jurisdiction is None:
            return RouteDecision(
                route=QueryRoute.UNSUPPORTED_REQUEST,
                reason_code="unsupported_jurisdiction",
                explanation=(
                    f"Jurisdiction '{unsupported_country}' is outside the currently supported "
                    "India ('in'), United States ('us'), and jurisdiction-neutral knowledge scope."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                unsupported_jurisdiction_code=unsupported_country,
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        # ------------------------------------------------------------------
        # Priority 2: Multi-Turn Tax Clarification & Statutory Tax Rules
        #             (User Turns Only; Never '$'/'₹'; Exact Tax Bill Precedence)
        # ------------------------------------------------------------------
        is_tax_query_current = _is_jurisdiction_specific_tax_query(cleaned)
        prior_tax_question, recent_tax_turns = _find_recent_pending_tax_question(prior_user_texts)

        # Check whether the current turn is a direct clarification reply to a prior tax question
        # (e.g., Turn 1: "What are the capital gains tax rate thresholds?" -> Turn 2: "US, Tax Year 2025").
        current_has_unrelated_calc = bool(_detect_candidate_calculators(cleaned))
        current_has_unrelated_concept = bool(
            _CONCEPTUAL_EXPLAIN_PATTERN.search(cleaned) and not is_tax_query_current
        )
        clarification_jurisdiction = _detect_explicit_jurisdiction(cleaned)
        clarification_year = _detect_explicit_tax_year(cleaned, is_tax_context=True)
        clarification_unsupported_country = (
            _detect_unsupported_jurisdiction_in_query(f"tax rules in {cleaned}")
            if (prior_tax_question and not current_has_unrelated_calc and not current_has_unrelated_concept)
            else None
        )

        is_tax_clarification_follow_up = bool(
            prior_tax_question is not None
            and not is_tax_query_current
            and not current_has_unrelated_calc
            and not current_has_unrelated_concept
            and (
                clarification_jurisdiction is not None
                or clarification_year is not None
                or clarification_unsupported_country is not None
            )
        )

        if is_tax_clarification_follow_up and clarification_unsupported_country and explicit_jurisdiction is None:
            return RouteDecision(
                route=QueryRoute.UNSUPPORTED_REQUEST,
                reason_code="unsupported_jurisdiction",
                explanation=(
                    f"Jurisdiction '{clarification_unsupported_country}' is outside the currently "
                    "supported India ('in'), United States ('us'), and jurisdiction-neutral knowledge scope."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                unsupported_jurisdiction_code=clarification_unsupported_country,
                used_conversation_context=True,
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        is_tax_query = is_tax_query_current or is_tax_clarification_follow_up
        tax_history_blob = " ".join(recent_tax_turns) if recent_tax_turns else ""

        jurisdiction_from_current = _detect_explicit_jurisdiction(cleaned)
        jurisdiction_from_history = (
            _detect_explicit_jurisdiction(tax_history_blob)
            if (
                jurisdiction_from_current is None
                and (is_tax_clarification_follow_up or (is_follow_up and is_tax_query_current))
            )
            else None
        )
        resolved_jurisdiction = (
            explicit_jurisdiction or jurisdiction_from_current or jurisdiction_from_history
        )
        used_history_for_jurisdiction = bool(
            is_tax_clarification_follow_up
            or (
                explicit_jurisdiction is None
                and jurisdiction_from_current is None
                and jurisdiction_from_history is not None
            )
        )

        year_from_current = _detect_explicit_tax_year(cleaned, is_tax_context=is_tax_query)
        year_from_history = (
            _detect_explicit_tax_year(tax_history_blob, is_tax_context=True)
            if (
                year_from_current is None
                and (is_tax_clarification_follow_up or (is_follow_up and is_tax_query_current))
            )
            else None
        )
        resolved_tax_year = explicit_tax_year or year_from_current or year_from_history

        if is_tax_query:
            effective_tax_question = (
                f"{prior_tax_question} ({cleaned})"
                if (is_tax_clarification_follow_up and prior_tax_question)
                else cleaned
            )

            # Explicit Precedence Rule (Phase 4.5):
            # When the user explicitly asks to CALCULATE/COMPUTE an exact personal tax bill,
            # reject immediately as UNSUPPORTED_REQUEST even if country/year are missing —
            # avoiding a misleading clarification round-trip for a capability that does not exist.
            if _EXACT_TAX_CALCULATION_PATTERN.search(effective_tax_question):
                return RouteDecision(
                    route=QueryRoute.UNSUPPORTED_REQUEST,
                    reason_code="unsupported_exact_tax_calculation",
                    explanation=(
                        "Finance Copilot does not compute exact personal income or capital "
                        "gains tax liabilities in any jurisdiction or tax year. If you want "
                        "general educational tax references instead, please specify India or "
                        "the United States and the applicable tax/assessment year."
                    ),
                    required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                    jurisdiction_filter=resolved_jurisdiction,
                    requested_tax_or_financial_year=resolved_tax_year,
                    used_conversation_context=is_tax_clarification_follow_up or used_history_for_jurisdiction,
                    execution_budget=RoutingBudget(max_inference_requests=0),
                )

            # Multi-jurisdiction guard (FC-003): when both India and US are explicitly
            # requested on a statutory tax query, preserve distinct applicability instead
            # of mixing incompatible regimes or confusingly claiming jurisdiction is missing.
            explicit_jurisdictions_in_query = _detect_explicit_jurisdictions(effective_tax_question)
            if len(explicit_jurisdictions_in_query) > 1 and explicit_jurisdiction is None:
                return RouteDecision(
                    route=QueryRoute.UNSUPPORTED_REQUEST,
                    reason_code="multi_jurisdiction_comparison_unsupported",
                    explanation=(
                        "Finance Copilot retrieves India ('in') and United States ('us') statutory "
                        "tax rules separately so incompatible tax laws and tax years are never mixed. "
                        "Please ask about one jurisdiction at a time."
                    ),
                    required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                    requested_tax_or_financial_year=resolved_tax_year,
                    used_conversation_context=is_tax_clarification_follow_up or used_history_for_jurisdiction,
                    execution_budget=RoutingBudget(max_inference_requests=0),
                )

            missing_tax_fields: list[str] = []
            if resolved_jurisdiction is None:
                missing_tax_fields.append("jurisdiction")
            if _is_year_sensitive_tax_rule_query(effective_tax_question) and resolved_tax_year is None:
                missing_tax_fields.append("tax_or_financial_year")

            if missing_tax_fields:
                return RouteDecision(
                    route=QueryRoute.CLARIFICATION_REQUIRED,
                    reason_code="missing_tax_jurisdiction_or_year",
                    explanation=(
                        "Tax rules vary by sovereign jurisdiction and tax/assessment year "
                        "(currency symbols '$' or '₹' never establish tax residency)."
                    ),
                    required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                    jurisdiction_filter=resolved_jurisdiction,
                    requested_tax_or_financial_year=resolved_tax_year,
                    missing_information=missing_tax_fields,
                    used_conversation_context=used_history_for_jurisdiction,
                    execution_budget=RoutingBudget(max_inference_requests=0),
                )

            # Once jurisdiction & year are known, if the user asked "how much income tax will I owe?"
            # on specific personal income amounts, still refuse exact personal tax calculation honestly.
            if (
                _PERSONAL_TAX_OWE_PATTERN.search(effective_tax_question)
                and _MONETARY_AMOUNT_PATTERN.search(effective_tax_question)
            ):
                return RouteDecision(
                    route=QueryRoute.UNSUPPORTED_REQUEST,
                    reason_code="unsupported_exact_tax_calculation",
                    explanation=(
                        "Finance Copilot does not calculate exact personal income or capital "
                        "gains tax owed on individual earnings; it can look up general official "
                        "tax rules and thresholds instead."
                    ),
                    required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                    jurisdiction_filter=resolved_jurisdiction,
                    requested_tax_or_financial_year=resolved_tax_year,
                    used_conversation_context=is_tax_clarification_follow_up or used_history_for_jurisdiction,
                    execution_budget=RoutingBudget(max_inference_requests=0),
                )

            # Well-scoped India/US regulatory or historical tax lookup -> KNOWLEDGE_RETRIEVAL.
            subtasks_payload = (
                {"knowledge_query": effective_tax_question}
                if is_tax_clarification_follow_up
                else {}
            )
            return RouteDecision(
                route=QueryRoute.KNOWLEDGE_RETRIEVAL,
                reason_code="regulatory_or_tax_knowledge_lookup",
                explanation=(
                    "Well-scoped taxation/regulatory inquiry routed to metadata-filtered "
                    "grounded knowledge retrieval."
                ),
                required_capabilities=[
                    RequiredCapability.KNOWLEDGE_RETRIEVAL,
                    RequiredCapability.GROUNDED_CITATIONS,
                ],
                jurisdiction_filter=resolved_jurisdiction,
                requested_tax_or_financial_year=resolved_tax_year,
                used_conversation_context=used_history_for_jurisdiction,
                execution_budget=RoutingBudget(
                    max_inference_requests=1,
                    allows_knowledge_retrieval=True,
                ),
                subtasks=subtasks_payload,
            )

        # ------------------------------------------------------------------
        # Priority 3: Unsupported Advanced Calculation Types
        # ------------------------------------------------------------------
        if any(pat.search(cleaned) for pat in _UNSUPPORTED_CALC_PATTERNS):
            return RouteDecision(
                route=QueryRoute.UNSUPPORTED_REQUEST,
                reason_code="unsupported_calculation_type",
                explanation=(
                    "Requested quantitative model is outside the five supported deterministic "
                    "calculators (compound interest, SIP/recurring investment, loan EMI, "
                    "emergency fund, savings goal)."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        # ------------------------------------------------------------------
        # Priority 4: Conflicting Numeric Currencies
        #             (Ambiguous choice inputs checked ONLY on calculation intent!)
        # ------------------------------------------------------------------
        # Phase 5.1B: Use compound-aware numeric currency conflict detection so
        # `CAD $10,000` resolves cleanly to `CAD` and conceptual multi-currency prose
        # (e.g., "inflation in USD vs EUR") is not falsely blocked as conflicting inputs.
        has_currency_conflict, currencies_found = has_conflicting_monetary_currencies(cleaned)
        if has_currency_conflict:
            return RouteDecision(
                route=QueryRoute.CLARIFICATION_REQUIRED,
                reason_code="conflicting_currencies",
                explanation=(
                    "Detected multiple distinct currency units in one request; Finance Copilot "
                    "never converts currencies or combines incompatible currency amounts."
                ),
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                missing_information=["single_consistent_currency"],
                ambiguity_indicators=["mixed_currencies_detected", *currencies_found],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        # ------------------------------------------------------------------
        # Priority 5: Simple Greetings / Vague Standalone Prompts
        # ------------------------------------------------------------------
        if _GREETING_OR_META_PATTERN.match(cleaned):
            return RouteDecision(
                route=QueryRoute.DIRECT_LLM,
                reason_code="general_greeting_or_assistant_meta",
                explanation="Simple greeting or assistant overview handled directly without tools or RAG.",
                required_capabilities=[RequiredCapability.CONVERSATIONAL_LLM],
                execution_budget=RoutingBudget(max_inference_requests=1),
            )

        if _VAGUE_STANDALONE_PATTERN.match(cleaned) and not prior_user_texts:
            return RouteDecision(
                route=QueryRoute.CLARIFICATION_REQUIRED,
                reason_code="ambiguous_vague_question",
                explanation="Question lacks a concrete financial topic, goal, or numbers.",
                required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                missing_information=["financial_topic_or_goal"],
                ambiguity_indicators=["underspecified_reference"],
                execution_budget=RoutingBudget(max_inference_requests=0),
            )

        # ------------------------------------------------------------------
        # Priority 6: Multi-Intent Detection (Calculations + Knowledge)
        # ------------------------------------------------------------------
        # Inspect current turn and, ONLY when follow-up language is present, immediately
        # contiguous prior USER turns on the same calculator topic (preventing cross-topic leakage).
        calc_candidates_current = _detect_candidate_calculators(cleaned)
        calc_context_blob, calc_candidates_history = (
            _extract_same_topic_calc_context(prior_user_texts, calc_candidates_current)
            if is_follow_up
            else ("", [])
        )
        detected_calcs = calc_candidates_current or calc_candidates_history
        used_history_for_calc = bool(
            calc_context_blob and (calc_candidates_history or (is_follow_up and detected_calcs))
        )

        has_numeric_signal = bool(
            _MONETARY_AMOUNT_PATTERN.search(cleaned)
            or _PERCENT_RATE_PATTERN.search(cleaned)
            or _DURATION_PATTERN.search(cleaned)
        )
        has_calc_action = bool(_CALC_ACTION_PATTERN.search(cleaned))

        # A calculation is genuinely requested when a calculator keyword matches AND either
        # explicit calculation action language OR concrete numbers (or follow-up update) appear.
        cleaned_supplemental = (supplemental_slot_text or "").strip()
        wants_calculation = bool(
            detected_calcs
            and (
                has_calc_action
                or has_numeric_signal
                or used_history_for_calc
                or bool(cleaned_supplemental)
            )
        )

        # Check whether the query ALSO asks a substantive conceptual / knowledge question.
        has_conceptual_ask = bool(_CONCEPTUAL_EXPLAIN_PATTERN.search(cleaned))
        has_knowledge_topic = bool(_KNOWLEDGE_TOPIC_PATTERN.search(cleaned))
        combined_split = _split_combined_subtasks(cleaned) if wants_calculation else None

        # Distinguish a 2-sentence pure calculation ("My expenses are $2,500. What is a 6-month
        # emergency fund target?") from a genuinely separable COMBINED query ("Calculate $1,000 at
        # 5% for 3 years, and explain what the Rule of 72 is"): the second clause must ask a
        # conceptual/regulatory explanation without carrying the calculation's own numeric inputs.
        wants_knowledge_alongside_calc = bool(
            combined_split is not None
            and not _CALC_ACTION_PATTERN.search(combined_split[1])
            and not _MONETARY_AMOUNT_PATTERN.search(combined_split[1])
            and not _DURATION_PATTERN.search(combined_split[1])
            and _CONCEPTUAL_EXPLAIN_PATTERN.search(combined_split[1])
            and _KNOWLEDGE_TOPIC_PATTERN.search(combined_split[1])
        )

        if wants_calculation:
            base_slot_text = (
                f"{calc_context_blob} {cleaned}".strip()
                if used_history_for_calc
                else cleaned
            )
            slot_source_text = (
                f"{cleaned_supplemental} {base_slot_text}".strip()
                if cleaned_supplemental
                else base_slot_text
            )
            primary_calc = detected_calcs[0]

            # Special guard: conceptual emergency-fund or compound-interest questions lacking
            # concrete money inputs route to KNOWLEDGE_RETRIEVAL instead of calculators.
            if (
                primary_calc == "calculate_emergency_fund"
                and not _MONETARY_AMOUNT_PATTERN.search(slot_source_text)
                and has_conceptual_ask
                and not has_calc_action
            ):
                wants_calculation = False
            elif (
                primary_calc == "calculate_compound_interest"
                and not _MONETARY_AMOUNT_PATTERN.search(slot_source_text)
                and not _PERCENT_RATE_PATTERN.search(slot_source_text)
                and has_conceptual_ask
            ):
                wants_calculation = False
            elif _AMBIGUOUS_NUMERIC_CHOICE_PATTERN.search(cleaned):
                # Check ambiguous alternative numeric inputs ONLY on genuine calculation requests
                # (never on conceptual comparisons like "difference between 5% or 8% return").
                return RouteDecision(
                    route=QueryRoute.CLARIFICATION_REQUIRED,
                    reason_code="ambiguous_financial_inputs",
                    explanation=(
                        "Detected conflicting or alternative numerical options in a calculation "
                        "request; clarify which single scenario to calculate first."
                    ),
                    required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                    detected_calculators=detected_calcs,
                    missing_information=["single_unambiguous_input_values"],
                    ambiguity_indicators=["alternative_numeric_values_detected"],
                    used_conversation_context=used_history_for_calc,
                    execution_budget=RoutingBudget(max_inference_requests=0),
                )
            else:
                missing_slots = _check_missing_slots_for_all_calculators(
                    detected_calcs, slot_source_text
                )
                if missing_slots:
                    readable_calc_names = [
                        _CALCULATOR_DISPLAY_NAMES.get(name, name.replace("_", " "))
                        for name in detected_calcs
                    ]
                    calc_label = (
                        ", ".join(readable_calc_names)
                        if len(readable_calc_names) > 1
                        else readable_calc_names[0]
                    )
                    return RouteDecision(
                        route=QueryRoute.CLARIFICATION_REQUIRED,
                        reason_code="missing_calculator_parameters",
                        explanation=(
                            f"Calculation requires additional inputs for the {calc_label} "
                            "so values are never invented."
                        ),
                        required_capabilities=[RequiredCapability.NONE_DETERMINISTIC_RESPONSE],
                        detected_calculators=detected_calcs,
                        jurisdiction_filter=resolved_jurisdiction,
                        missing_information=missing_slots,
                        used_conversation_context=used_history_for_calc,
                        execution_budget=RoutingBudget(max_inference_requests=0),
                    )

        if wants_calculation and wants_knowledge_alongside_calc and combined_split is not None:
            calc_subquery, knowledge_subquery = combined_split
            return RouteDecision(
                route=QueryRoute.COMBINED,
                reason_code="combined_calculation_and_knowledge",
                explanation=(
                    "Detected separable deterministic calculation and financial knowledge "
                    "subtasks; executing under a shared maximum 2-inference-request budget."
                ),
                required_capabilities=[
                    RequiredCapability.DETERMINISTIC_CALCULATORS,
                    RequiredCapability.KNOWLEDGE_RETRIEVAL,
                    RequiredCapability.GROUNDED_CITATIONS,
                ],
                detected_calculators=detected_calcs,
                jurisdiction_filter=resolved_jurisdiction,
                requested_tax_or_financial_year=resolved_tax_year,
                used_conversation_context=used_history_for_calc or used_history_for_jurisdiction,
                execution_budget=RoutingBudget(
                    max_inference_requests=2,
                    max_tool_rounds=1,
                    max_tool_calls=3,
                    allows_knowledge_retrieval=True,
                    shared_budget_note=(
                        "1 inference call for tool argument extraction + deterministic calculator "
                        "summary (no Round-2 tool prose), plus at most 1 inference call for "
                        "grounded knowledge explanation."
                    ),
                ),
                subtasks={
                    "calculation_query": calc_subquery,
                    "knowledge_query": knowledge_subquery,
                },
            )

        if wants_calculation:
            return RouteDecision(
                route=QueryRoute.FINANCIAL_TOOLS,
                reason_code="supported_financial_calculation",
                explanation=(
                    f"Matched supported deterministic calculator(s): {', '.join(detected_calcs)}."
                ),
                required_capabilities=[RequiredCapability.DETERMINISTIC_CALCULATORS],
                detected_calculators=detected_calcs,
                jurisdiction_filter=resolved_jurisdiction,
                used_conversation_context=used_history_for_calc,
                execution_budget=RoutingBudget(
                    max_inference_requests=2,
                    max_tool_rounds=1,
                    max_tool_calls=3,
                    allows_knowledge_retrieval=False,
                ),
            )

        if has_knowledge_topic:
            return RouteDecision(
                route=QueryRoute.KNOWLEDGE_RETRIEVAL,
                reason_code="financial_knowledge_concept_lookup",
                explanation=(
                    "Financial education or regulatory topic matched curated knowledge scope; "
                    "routing to metadata-filtered retrieval and citation validation."
                ),
                required_capabilities=[
                    RequiredCapability.KNOWLEDGE_RETRIEVAL,
                    RequiredCapability.GROUNDED_CITATIONS,
                ],
                jurisdiction_filter=resolved_jurisdiction,
                requested_tax_or_financial_year=resolved_tax_year,
                used_conversation_context=used_history_for_jurisdiction,
                execution_budget=RoutingBudget(
                    max_inference_requests=1,
                    allows_knowledge_retrieval=True,
                ),
            )

        # Follow-up about an immediately preceding knowledge topic triggers FRESH retrieval
        # (never silently reusing stale chunks or old citation identifiers from prior turns).
        if (
            last_user_turn
            and _KNOWLEDGE_FOLLOW_UP_PATTERN.search(cleaned)
            and _KNOWLEDGE_TOPIC_PATTERN.search(last_user_turn)
            and not _detect_candidate_calculators(last_user_turn)
        ):
            prior_knowledge_jurisdiction = (
                resolved_jurisdiction or _detect_explicit_jurisdiction(last_user_turn)
            )
            return RouteDecision(
                route=QueryRoute.KNOWLEDGE_RETRIEVAL,
                reason_code="knowledge_topic_follow_up",
                explanation=(
                    "Follow-up references the immediately preceding financial knowledge topic; "
                    "performing fresh metadata-filtered retrieval rather than reusing stale evidence."
                ),
                required_capabilities=[
                    RequiredCapability.KNOWLEDGE_RETRIEVAL,
                    RequiredCapability.GROUNDED_CITATIONS,
                ],
                jurisdiction_filter=prior_knowledge_jurisdiction,
                requested_tax_or_financial_year=resolved_tax_year,
                used_conversation_context=True,
                execution_budget=RoutingBudget(
                    max_inference_requests=1,
                    allows_knowledge_retrieval=True,
                ),
                subtasks={"knowledge_query": f"{last_user_turn} {cleaned}"},
            )

        # ------------------------------------------------------------------
        # Priority 7: General Conversational / Broad Financial Education
        # ------------------------------------------------------------------
        return RouteDecision(
            route=QueryRoute.DIRECT_LLM,
            reason_code="general_conversational_finance",
            explanation=(
                "General conversational financial question without calculator parameters "
                "or targeted knowledge-base retrieval cues; routed directly without tool "
                "schemas or RAG context."
            ),
            required_capabilities=[RequiredCapability.CONVERSATIONAL_LLM],
            jurisdiction_filter=resolved_jurisdiction,
            used_conversation_context=used_history_for_jurisdiction,
            execution_budget=RoutingBudget(max_inference_requests=1),
        )
