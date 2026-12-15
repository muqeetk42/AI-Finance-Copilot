"""Deterministic, minimal-context personalization planner for Phase 6.2.

Privacy, Governance, and Safety Invariants:
1. Opt-in only: when `personalization_enabled` is False (or no profile exists), returns
   an empty plan with `used=False` and ZERO saved profile or goal fields exposed.
2. No PII leakage: `PersonalizationProfileSnapshot` structurally excludes user IDs, email
   addresses, display names, password hashes, and session tokens.
3. Minimal scoped selection: selects ONLY the smallest subset of fields relevant to the
   current user prompt (never dumps an entire financial profile on every turn).
4. Current-turn precedence: explicit numbers or currencies stated in the active user turn
   ALWAYS take precedence over saved profile values without mutating stored profile rows.
5. Unknown vs zero discipline: SQL NULL (`None`) financial values remain strictly unknown
   and are never defaulted to zero.
6. Category & currency discipline: essential/other expenses never double-count debt
   payments; incompatible currencies trigger deterministic clarification rather than
   silent FX assumptions; currency never implies tax/sovereign jurisdiction.
7. Corpus isolation: private profile context is NEVER injected into shared RAG queries.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
import re

from app.finance.currency import extract_currency_markers_from_text
from app.finance.input_validation import (
    _EXISTING_SAVINGS_PATTERNS,
    _MONTHLY_CONTRIBUTION_PATTERNS,
    _MONTHLY_EXPENSES_PATTERNS,
    _TARGET_AMOUNT_PATTERNS,
    _extract_role_anchored_amounts,
    extract_explicit_durations,
    extract_explicit_monetary_values,
)
from app.finance.models import (
    DEFAULT_MONETARY_DECIMALS,
    MAX_DURATION_MONTHS,
    format_decimal_fixed,
    quantize_money,
)
from app.schemas.profile import (
    format_persisted_money,
    minor_unit_decimals_for_currency,
)


@dataclass(frozen=True)
class PersonalizationGoalSnapshot:
    """Minimal, non-PII snapshot of one active user financial goal."""

    id: str
    name: str
    category: str
    target_amount: Decimal
    currency: str
    current_saved_amount: Decimal | None
    target_date: date | None
    status: str


@dataclass(frozen=True)
class PersonalizationProfileSnapshot:
    """Minimal, non-PII snapshot of a user's saved financial baseline for personalization.

    Structurally omits `user_id`, `email`, `display_name`, passwords, and sessions so
    identity attributes can never leak through personalization prompts.
    """

    preferred_currency: str | None
    country_or_jurisdiction: str | None
    monthly_income: Decimal | None
    monthly_essential_expenses: Decimal | None
    monthly_other_expenses: Decimal | None
    monthly_debt_payments: Decimal | None
    existing_liquid_savings: Decimal | None
    risk_preference: str | None
    personalization_enabled: bool
    goals: tuple[PersonalizationGoalSnapshot, ...] = ()


@dataclass(frozen=True)
class PersonalizationPlan:
    """Execution directives produced before routing, calculator dispatch, or LLM inference."""

    used: bool = False
    fields_used: tuple[str, ...] = ()
    disclosure_notice: str | None = None
    supplemental_slot_text: str | None = None
    llm_context_block: str | None = None
    conflict_or_missing_clarification: str | None = None
    missing_fields: tuple[str, ...] = ()
    deterministic_cashflow_reply: str | None = None
    explicit_jurisdiction_hint: str | None = None


# Topic detection patterns (kept narrow and self-contained to avoid circular imports).
_EMERGENCY_TOPIC_PATTERN = re.compile(
    r"\b(?:emergency\s+fund|rainy\s+day\s+fund|emergency\s+(?:savings|buffer|cushion|reserve)|"
    r"\d+\s+months?\s+of\s+(?:essential\s+)?expenses)\b",
    re.IGNORECASE,
)
_CASHFLOW_TOPIC_PATTERN = re.compile(
    r"\b(?:monthly\s+(?:savings(?:\s+capacity)?|surplus|cash\s*flow|leftover|margin|disposable)|"
    r"how\s+much\s+can\s+i\s+save(?:\s+(?:each|every|per)\s+month|\s+monthly)?|"
    r"net\s+monthly\s+(?:savings|surplus|income)|"
    r"what\s+is\s+my\s+monthly\s+(?:surplus|savings|cash\s*flow))\b",
    re.IGNORECASE,
)
_SAVINGS_GOAL_TOPIC_PATTERN = re.compile(
    r"\b(?:savings?\s+goal|reach\s+(?:my|the)\s+(?:goal|target)|reach\s+target|save\s+toward|"
    r"my\s+goal|saved\s+goal|goal\s+progress|target\s+date)\b",
    re.IGNORECASE,
)
_LOAN_OR_SIP_OR_COMPOUND_PATTERN = re.compile(
    r"\b(?:emi|loan|mortgage|monthly\s+payment|sip|systematic\s+investment|"
    r"recurring\s+investment|compound\s+interest|compounding)\b",
    re.IGNORECASE,
)
_RISK_OR_INVESTMENT_EDUCATION_PATTERN = re.compile(
    r"\b(?:risk\s+(?:tolerance|preference|profile|appetite)|asset\s+allocation|"
    r"portfolio\s+mix|conservative|moderate|growth\s+(?:portfolio|allocation)|"
    r"how\s+should\s+i\s+(?:think\s+about|approach)\s+investing)\b",
    re.IGNORECASE,
)
_EXPLICIT_SAVED_JURISDICTION_PATTERN = re.compile(
    r"\b(?:my\s+(?:country|jurisdiction|saved\s+(?:country|jurisdiction))|"
    r"where\s+i\s+live|based\s+on\s+my\s+(?:country|jurisdiction))\b",
    re.IGNORECASE,
)

# Category keywords mapped to `FinancialGoal.category` for goal disambiguation.
_GOAL_CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "emergency_fund": ("emergency", "rainy day", "cushion"),
    "education": ("education", "tuition", "college", "university", "school"),
    "home_purchase": ("home", "house", "down payment", "property", "apartment"),
    "retirement": ("retirement", "retire", "pension"),
    "debt_payoff": ("debt", "payoff", "loan payoff", "credit card"),
    "travel": ("travel", "vacation", "trip"),
    "major_purchase": ("car", "vehicle", "wedding", "laptop", "major purchase"),
}

_FIELD_DISPLAY_LABELS: dict[str, str] = {
    "preferred_currency": "preferred currency",
    "country_or_jurisdiction": "saved jurisdiction",
    "monthly_income": "monthly income",
    "monthly_essential_expenses": "essential monthly expenses (excluding debt)",
    "monthly_other_expenses": "other monthly expenses (excluding debt)",
    "monthly_debt_payments": "monthly debt payments",
    "existing_liquid_savings": "existing liquid savings",
    "risk_preference": "risk preference",
    "goal": "saved financial goal",
}


def _build_disclosure_notice(fields_used: list[str], extra_note: str | None = None) -> str:
    """Format a transparent disclosure telling the user exactly which saved fields were applied."""
    labels = [_FIELD_DISPLAY_LABELS.get(field, field) for field in fields_used]
    joined = ", ".join(labels)
    notice = (
        f"Personalized using your saved settings ({joined}). "
        "Any explicit numbers or instructions in your current message take precedence."
    )
    if extra_note:
        return f"{notice} {extra_note}"
    return notice


def _format_currency_amount(amount: Decimal, currency_code: str | None) -> str:
    """Format a Decimal monetary amount cleanly with an optional ISO currency prefix."""
    formatted = format_persisted_money(amount, currency_code=currency_code)
    assert formatted is not None
    return f"{currency_code} {formatted}" if currency_code else formatted


def _check_currency_conflict(
    prompt_markers: set[str],
    saved_currency: str | None,
) -> tuple[bool, str | None]:
    """Detect incompatible ISO currencies between current prompt and saved profile/goal data."""
    if not saved_currency or not prompt_markers:
        return False, None
    explicit_iso_codes = {
        marker
        for marker in prompt_markers
        if marker not in {"AMBIGUOUS_DOLLAR", "AMBIGUOUS_YEN"}
    }
    if explicit_iso_codes and saved_currency not in explicit_iso_codes:
        prompt_list = ", ".join(sorted(explicit_iso_codes))
        return (
            True,
            f"Your current message uses {prompt_list}, whereas your saved financial data uses "
            f"{saved_currency}. Finance Copilot does not convert or combine different currencies. "
            f"Please specify all amounts in {prompt_list} or update/align your saved currency.",
        )
    # Bare '$' is compatible with dollar currencies (USD/CAD/AUD) if treated explicitly,
    # while bare '$' paired with non-dollar saved INR/EUR/GBP conflicts clearly.
    if "AMBIGUOUS_DOLLAR" in prompt_markers and saved_currency not in {"USD", "CAD", "AUD"}:
        return (
            True,
            f"Your current message uses '$', which conflicts with your saved currency ({saved_currency}). "
            f"Please clarify the single currency you want to use.",
        )
    if "AMBIGUOUS_YEN" in prompt_markers and saved_currency not in {"JPY", "CNY"}:
        return (
            True,
            f"Your current message uses '¥', which conflicts with your saved currency ({saved_currency}). "
            f"Please clarify the single currency you want to use.",
        )
    return False, None


def _months_until_target_date(target_date: date, *, reference_date: date | None = None) -> int | None:
    """Convert a future target_date into whole calendar months (>= 1 and <= MAX_DURATION_MONTHS)."""
    today = reference_date or date.today()
    month_diff = (target_date.year - today.year) * 12 + (target_date.month - today.month)
    if target_date.day > today.day:
        month_diff += 1
    if month_diff <= 0 or month_diff > MAX_DURATION_MONTHS:
        return None
    return month_diff


def _match_goal_for_prompt(
    user_message: str,
    active_goals: tuple[PersonalizationGoalSnapshot, ...],
) -> tuple[PersonalizationGoalSnapshot | None, str | None]:
    """Resolve the single unambiguous active goal referenced by `user_message`."""
    if not active_goals:
        return None, None

    normalized_prompt = re.sub(r"[^a-z0-9\s]", " ", user_message.lower())
    prompt_tokens = {tok for tok in normalized_prompt.split() if len(tok) >= 3}

    scored: list[tuple[int, PersonalizationGoalSnapshot]] = []
    for goal in active_goals:
        goal_norm = re.sub(r"[^a-z0-9\s]", " ", goal.name.lower()).strip()
        score = 0
        if goal_norm and goal_norm in normalized_prompt:
            score += 10
        else:
            goal_tokens = {tok for tok in goal_norm.split() if len(tok) >= 3}
            score += len(goal_tokens & prompt_tokens) * 3
        for hint in _GOAL_CATEGORY_HINTS.get(goal.category, ()):
            if hint in normalized_prompt:
                score += 2
        if score > 0:
            scored.append((score, goal))

    if scored:
        scored.sort(key=lambda item: item[0], reverse=True)
        top_score = scored[0][0]
        tied = [item[1] for item in scored if item[0] == top_score]
        if len(tied) == 1:
            return tied[0], None
        names = ", ".join(f"'{g.name}' ({g.currency} {format_decimal_fixed(g.target_amount)})" for g in tied)
        return (
            None,
            f"Multiple saved goals match your question ({names}). Please specify which goal you want to evaluate.",
        )

    if len(active_goals) == 1:
        return active_goals[0], None

    names = ", ".join(f"'{g.name}'" for g in active_goals)
    return (
        None,
        f"You have multiple active saved goals ({names}). Please name the goal you would like to analyze.",
    )


def build_personalization_plan(
    *,
    user_message: str,
    profile_snapshot: PersonalizationProfileSnapshot | None,
    reference_date: date | None = None,
) -> PersonalizationPlan:
    """Build a strict, minimal-context personalization plan from non-PII saved user settings."""
    if profile_snapshot is None or not profile_snapshot.personalization_enabled:
        return PersonalizationPlan(used=False)

    cleaned_prompt = user_message.strip()
    if not cleaned_prompt:
        return PersonalizationPlan(used=False)

    prompt_currency_markers = extract_currency_markers_from_text(cleaned_prompt, numeric_only=False)
    prompt_amounts = extract_explicit_monetary_values(cleaned_prompt)
    prompt_years, prompt_months = extract_explicit_durations(cleaned_prompt)
    prompt_has_duration = bool(prompt_years or prompt_months)

    # Check if the user explicitly referenced any saved goal by name even without the word "goal".
    active_goals = tuple(g for g in profile_snapshot.goals if g.status == "active")
    lowered_prompt = cleaned_prompt.lower()
    explicit_goal_name_hit = any(
        g.name.strip().lower() in lowered_prompt for g in active_goals if g.name.strip()
    )

    is_cashflow = bool(_CASHFLOW_TOPIC_PATTERN.search(cleaned_prompt))
    is_emergency = bool(_EMERGENCY_TOPIC_PATTERN.search(cleaned_prompt))
    is_goal = bool(_SAVINGS_GOAL_TOPIC_PATTERN.search(cleaned_prompt) or explicit_goal_name_hit)
    is_other_calc = bool(_LOAN_OR_SIP_OR_COMPOUND_PATTERN.search(cleaned_prompt))
    is_risk_question = bool(_RISK_OR_INVESTMENT_EDUCATION_PATTERN.search(cleaned_prompt))

    # Explicit jurisdiction hint ONLY from user-stored jurisdiction (never inferred from currency!).
    explicit_jurisdiction_hint: str | None = None
    jurisdiction_fields: list[str] = []
    if (
        profile_snapshot.country_or_jurisdiction
        and _EXPLICIT_SAVED_JURISDICTION_PATTERN.search(cleaned_prompt)
    ):
        explicit_jurisdiction_hint = profile_snapshot.country_or_jurisdiction
        jurisdiction_fields.append("country_or_jurisdiction")

    # 1. Monthly Savings / Cash-Flow Capacity Queries (deterministic subtraction, zero double-counting debt).
    if is_cashflow:
        has_conflict, conflict_msg = _check_currency_conflict(
            prompt_currency_markers,
            profile_snapshot.preferred_currency,
        )
        if has_conflict:
            return PersonalizationPlan(
                used=True,
                fields_used=("preferred_currency",),
                conflict_or_missing_clarification=conflict_msg,
                missing_fields=("single_consistent_currency",),
            )

        # If the user already stated complete explicit monetary values in the prompt (e.g. >= 2 numbers),
        # let current prompt take precedence rather than substituting profile values.
        if len(prompt_amounts) >= 2:
            if profile_snapshot.preferred_currency and not prompt_currency_markers:
                fields = ["preferred_currency"]
                return PersonalizationPlan(
                    used=True,
                    fields_used=tuple(fields),
                    disclosure_notice=_build_disclosure_notice(fields),
                    supplemental_slot_text=f"Preferred currency: {profile_snapshot.preferred_currency}.",
                    llm_context_block=(
                        f"User preferred currency: {profile_snapshot.preferred_currency}. "
                        "Use only the monetary amounts provided in the user's current message."
                    ),
                )
            return PersonalizationPlan(used=False)

        missing_cashflow: list[str] = []
        if profile_snapshot.monthly_income is None:
            missing_cashflow.append("monthly_income")
        if profile_snapshot.monthly_essential_expenses is None:
            missing_cashflow.append("monthly_essential_expenses")
        if profile_snapshot.monthly_other_expenses is None:
            missing_cashflow.append("monthly_other_expenses")
        if profile_snapshot.monthly_debt_payments is None:
            missing_cashflow.append("monthly_debt_payments")

        used_fields = [
            f
            for f in (
                "preferred_currency" if profile_snapshot.preferred_currency else None,
                "monthly_income" if profile_snapshot.monthly_income is not None else None,
                "monthly_essential_expenses"
                if profile_snapshot.monthly_essential_expenses is not None
                else None,
                "monthly_other_expenses"
                if profile_snapshot.monthly_other_expenses is not None
                else None,
                "monthly_debt_payments"
                if profile_snapshot.monthly_debt_payments is not None
                else None,
            )
            if f is not None
        ]

        if missing_cashflow:
            known_lines: list[str] = []
            curr = profile_snapshot.preferred_currency
            if profile_snapshot.monthly_income is not None:
                known_lines.append(
                    f"- Monthly income: {_format_currency_amount(profile_snapshot.monthly_income, curr)}"
                )
            if profile_snapshot.monthly_essential_expenses is not None:
                known_lines.append(
                    "- Monthly essential expenses (excluding debt): "
                    f"{_format_currency_amount(profile_snapshot.monthly_essential_expenses, curr)}"
                )
            if profile_snapshot.monthly_other_expenses is not None:
                known_lines.append(
                    "- Monthly other expenses (excluding debt): "
                    f"{_format_currency_amount(profile_snapshot.monthly_other_expenses, curr)}"
                )
            if profile_snapshot.monthly_debt_payments is not None:
                known_lines.append(
                    f"- Monthly debt payments: {_format_currency_amount(profile_snapshot.monthly_debt_payments, curr)}"
                )
            missing_labels = ", ".join(_FIELD_DISPLAY_LABELS.get(m, m) for m in missing_cashflow)
            known_block = (
                "Saved values currently on file:\n" + "\n".join(known_lines) + "\n\n"
                if known_lines
                else ""
            )
            clarification_text = (
                f"{known_block}"
                f"To calculate your monthly savings capacity accurately without guessing or assuming "
                f"blank fields are zero, please provide or update these missing profile items: "
                f"{missing_labels}."
            )
            return PersonalizationPlan(
                used=bool(used_fields),
                fields_used=tuple(used_fields),
                disclosure_notice=_build_disclosure_notice(used_fields) if used_fields else None,
                conflict_or_missing_clarification=clarification_text,
                missing_fields=tuple(missing_cashflow),
            )

        # All four monthly cash-flow components are explicitly known (including explicit 0).
        curr = profile_snapshot.preferred_currency
        decimals = minor_unit_decimals_for_currency(curr) if curr else DEFAULT_MONETARY_DECIMALS
        income = profile_snapshot.monthly_income or Decimal("0")
        essential = profile_snapshot.monthly_essential_expenses or Decimal("0")
        other = profile_snapshot.monthly_other_expenses or Decimal("0")
        debt = profile_snapshot.monthly_debt_payments or Decimal("0")

        total_outflows = quantize_money(essential + other + debt, minor_unit_decimals=decimals)
        net_monthly_savings = quantize_money(income - total_outflows, minor_unit_decimals=decimals)

        cashflow_reply = (
            "Estimated Monthly Cash-Flow Breakdown (Educational Summary):\n"
            f"- Monthly income: {_format_currency_amount(income, curr)}\n"
            f"- Essential expenses (excluding debt): {_format_currency_amount(essential, curr)}\n"
            f"- Other expenses (excluding debt): {_format_currency_amount(other, curr)}\n"
            f"- Monthly debt payments (separate category, not double-counted): {_format_currency_amount(debt, curr)}\n"
            f"- Total monthly outflows: {_format_currency_amount(total_outflows, curr)}\n"
            f"- Estimated net monthly savings capacity: {_format_currency_amount(net_monthly_savings, curr)}\n\n"
            "Note: This deterministic subtraction uses your saved baseline categories (excluding "
            "debt from living expenses so debt is counted once). Any explicit numbers you provide in "
            "chat override saved values, and this figure is an educational estimate rather than a budget guarantee."
        )
        return PersonalizationPlan(
            used=True,
            fields_used=tuple(used_fields),
            disclosure_notice=_build_disclosure_notice(
                used_fields,
                "Essential and other expenses exclude debt payments so debt is counted once.",
            ),
            deterministic_cashflow_reply=cashflow_reply,
        )

    # 2. Emergency Fund Queries (select ONLY preferred_currency, monthly_essential_expenses, existing_liquid_savings).
    if is_emergency:
        is_personal_or_calc_emergency = bool(
            prompt_amounts
            or prompt_has_duration
            or re.search(
                r"\b(?:my|me|i|calculate|compute|how\s+much|target|gap|shortfall|need|save|profile|baseline)\b",
                cleaned_prompt,
                re.IGNORECASE,
            )
        )
        if not is_personal_or_calc_emergency:
            return PersonalizationPlan(used=False)

        prompt_expenses = _extract_role_anchored_amounts(cleaned_prompt, _MONTHLY_EXPENSES_PATTERNS)
        prompt_existing = _extract_role_anchored_amounts(cleaned_prompt, _EXISTING_SAVINGS_PATTERNS)
        # If the user gave monetary numbers without role phrases, don't overwrite them blindly with saved expenses.
        prompt_supplied_expenses = bool(prompt_expenses or prompt_amounts)
        prompt_supplied_existing = bool(prompt_existing)

        needs_saved_expenses = (
            not prompt_supplied_expenses and profile_snapshot.monthly_essential_expenses is not None
        )
        needs_saved_existing = (
            not prompt_supplied_existing and profile_snapshot.existing_liquid_savings is not None
        )

        if needs_saved_expenses or needs_saved_existing:
            has_conflict, conflict_msg = _check_currency_conflict(
                prompt_currency_markers,
                profile_snapshot.preferred_currency,
            )
            if has_conflict:
                return PersonalizationPlan(
                    used=True,
                    fields_used=("preferred_currency",),
                    conflict_or_missing_clarification=conflict_msg,
                    missing_fields=("single_consistent_currency",),
                )

        curr = profile_snapshot.preferred_currency
        curr_prefix = f"{curr} " if curr and not prompt_currency_markers else ""
        slot_clauses: list[str] = []
        llm_lines: list[str] = []
        used_fields: list[str] = []

        if curr and not prompt_currency_markers:
            used_fields.append("preferred_currency")
            llm_lines.append(f"- Preferred currency: {curr}")
        if needs_saved_expenses and profile_snapshot.monthly_essential_expenses is not None:
            exp_text = format_persisted_money(
                profile_snapshot.monthly_essential_expenses,
                currency_code=curr,
            )
            assert exp_text is not None
            slot_clauses.append(
                f"essential monthly expenses is {curr_prefix}{exp_text}."
            )
            llm_lines.append(
                "- Saved essential monthly expenses (excluding debt): "
                f"{_format_currency_amount(profile_snapshot.monthly_essential_expenses, curr)}"
            )
            used_fields.append("monthly_essential_expenses")
        if needs_saved_existing and profile_snapshot.existing_liquid_savings is not None:
            sav_text = format_persisted_money(
                profile_snapshot.existing_liquid_savings,
                currency_code=curr,
            )
            assert sav_text is not None
            slot_clauses.append(f"existing savings is {curr_prefix}{sav_text}.")
            llm_lines.append(
                "- Saved existing liquid savings: "
                f"{_format_currency_amount(profile_snapshot.existing_liquid_savings, curr)}"
            )
            used_fields.append("existing_liquid_savings")

        if not used_fields:
            return PersonalizationPlan(used=False)

        return PersonalizationPlan(
            used=True,
            fields_used=tuple(used_fields),
            disclosure_notice=_build_disclosure_notice(used_fields),
            supplemental_slot_text=" ".join(slot_clauses) if slot_clauses else None,
            llm_context_block=(
                "Scoped saved financial baseline (minimal relevant fields only; current user "
                "message always takes precedence):\n" + "\n".join(llm_lines)
            ),
        )

    # 3. Savings Goal Queries (select ONLY the matching active goal + target/progress + preferred_currency).
    if is_goal:
        matched_goal, goal_clarification = _match_goal_for_prompt(cleaned_prompt, active_goals)
        if goal_clarification is not None:
            return PersonalizationPlan(
                used=True,
                fields_used=("goal",),
                conflict_or_missing_clarification=goal_clarification,
                missing_fields=("goal_selection",),
            )
        if matched_goal is None:
            # No saved goal on file; pass only preferred currency if prompt lacked one.
            if profile_snapshot.preferred_currency and not prompt_currency_markers:
                return PersonalizationPlan(
                    used=True,
                    fields_used=("preferred_currency",),
                    disclosure_notice=_build_disclosure_notice(["preferred_currency"]),
                    supplemental_slot_text=f"Preferred currency is {profile_snapshot.preferred_currency}.",
                    llm_context_block=f"Preferred currency: {profile_snapshot.preferred_currency}.",
                )
            return PersonalizationPlan(used=False)

        prompt_targets = _extract_role_anchored_amounts(cleaned_prompt, _TARGET_AMOUNT_PATTERNS)
        prompt_existing = _extract_role_anchored_amounts(cleaned_prompt, _EXISTING_SAVINGS_PATTERNS)
        use_saved_target = not bool(prompt_targets or prompt_amounts)
        use_saved_existing = (
            not prompt_existing and matched_goal.current_saved_amount is not None
        )

        if use_saved_target or use_saved_existing:
            has_conflict, conflict_msg = _check_currency_conflict(
                prompt_currency_markers,
                matched_goal.currency,
            )
            if has_conflict:
                return PersonalizationPlan(
                    used=True,
                    fields_used=("goal",),
                    conflict_or_missing_clarification=conflict_msg,
                    missing_fields=("single_consistent_currency",),
                )

        slot_clauses = []
        llm_lines = [
            f"- Matched active goal: {matched_goal.name} (category: {matched_goal.category}, currency: {matched_goal.currency})"
        ]
        used_fields = ["goal"]
        curr_prefix = f"{matched_goal.currency} " if not prompt_currency_markers else ""

        if use_saved_target:
            target_text = format_persisted_money(
                matched_goal.target_amount,
                currency_code=matched_goal.currency,
            )
            assert target_text is not None
            slot_clauses.append(f"target amount is {curr_prefix}{target_text}.")
            llm_lines.append(
                f"- Goal target amount: {_format_currency_amount(matched_goal.target_amount, matched_goal.currency)}"
            )

        if use_saved_existing and matched_goal.current_saved_amount is not None:
            saved_text = format_persisted_money(
                matched_goal.current_saved_amount,
                currency_code=matched_goal.currency,
            )
            assert saved_text is not None
            slot_clauses.append(f"existing savings is {curr_prefix}{saved_text}.")
            llm_lines.append(
                f"- Current saved amount toward goal: {_format_currency_amount(matched_goal.current_saved_amount, matched_goal.currency)}"
            )
        elif matched_goal.current_saved_amount is None:
            llm_lines.append(
                "- Current saved amount toward goal: unknown (do not assume zero unless the user confirms)."
            )

        if not prompt_has_duration and matched_goal.target_date is not None:
            months_remaining = _months_until_target_date(
                matched_goal.target_date,
                reference_date=reference_date,
            )
            if months_remaining is not None:
                slot_clauses.append(f"for {months_remaining} months.")
                llm_lines.append(
                    f"- Target date: {matched_goal.target_date.isoformat()} (approximately {months_remaining} months remaining)"
                )

        llm_lines.append(
            "- Educational note: Goal timelines and expected returns are planning estimates only, not guarantees."
        )

        return PersonalizationPlan(
            used=True,
            fields_used=tuple(used_fields),
            disclosure_notice=_build_disclosure_notice(
                used_fields,
                "Goal targets and assumed returns are planning estimates, not guarantees.",
            ),
            supplemental_slot_text=" ".join(slot_clauses) if slot_clauses else None,
            llm_context_block=(
                "Scoped saved financial goal (current user message overrides saved parameters):\n"
                + "\n".join(llm_lines)
            ),
        )

    # 4. General Calculator / Risk Preference / Explicit Jurisdiction Hints.
    used_fields = list(jurisdiction_fields)
    llm_lines: list[str] = []
    slot_clauses: list[str] = []

    if explicit_jurisdiction_hint:
        llm_lines.append(f"- User-provided jurisdiction: {explicit_jurisdiction_hint}")

    if is_risk_question and profile_snapshot.risk_preference:
        used_fields.append("risk_preference")
        llm_lines.append(
            f"- Stated educational risk preference: {profile_snapshot.risk_preference} "
            "(general comfort indicator only, not a guarantee of returns or personal suitability ruling)."
        )

    if (is_other_calc or is_risk_question) and profile_snapshot.preferred_currency and not prompt_currency_markers:
        used_fields.append("preferred_currency")
        llm_lines.append(f"- Preferred currency: {profile_snapshot.preferred_currency}")
        if is_other_calc and prompt_amounts:
            # Supply preferred currency ONLY when prompt gave numbers without a currency marker.
            slot_clauses.append(f"Preferred currency: {profile_snapshot.preferred_currency}.")

    if not used_fields:
        return PersonalizationPlan(used=False)

    return PersonalizationPlan(
        used=True,
        fields_used=tuple(used_fields),
        disclosure_notice=_build_disclosure_notice(used_fields),
        supplemental_slot_text=" ".join(slot_clauses) if slot_clauses else None,
        llm_context_block="\n".join(llm_lines) if llm_lines else None,
        explicit_jurisdiction_hint=explicit_jurisdiction_hint,
    )
