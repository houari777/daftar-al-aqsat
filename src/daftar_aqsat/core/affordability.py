"""Transparent affordability calculations; never auto-approve or reject a customer."""
from dataclasses import dataclass
from typing import Iterable


@dataclass(frozen=True)
class SalaryMonth:
    month: str
    net_salary_da: int
    confirmed: bool = True


@dataclass(frozen=True)
class Commitment:
    description: str
    amount_da: int
    confirmed: bool = True


@dataclass(frozen=True)
class AffordabilityResult:
    average_net_salary_da: int
    one_third_limit_da: int
    existing_commitments_da: int
    proposed_installment_da: int
    total_with_proposal_da: int
    capacity_before_proposal_da: int
    remaining_capacity_da: int
    exceeds_one_third: bool
    warning_da: int
    months_used: tuple[str, ...]
    debt_ratio_percent: float = 0.0
    assessment: str = "suitable"  # suitable | review | exceeds_capacity
    assessment_label_ar: str = "مناسب"


def assess_affordability(
    salary_months: Iterable[SalaryMonth],
    commitments: Iterable[Commitment],
    proposed_installment_da: int,
) -> AffordabilityResult:
    """Assess the latest three confirmed salary months and confirmed commitments.

    Values are integer Algerian dinars (DA). OCR values must be reviewed and
    confirmed by a human before being passed here. This function provides a
    warning only; the business owner makes the final decision.
    """
    if proposed_installment_da < 0:
        raise ValueError("القسط المقترح لا يمكن أن يكون سالباً")

    valid_months = sorted(
        (m for m in salary_months if m.confirmed and m.net_salary_da >= 0),
        key=lambda m: m.month,
        reverse=True,
    )[:3]
    if len(valid_months) < 3:
        raise ValueError("يلزم تأكيد كشوف راتب ثلاثة أشهر قبل إجراء التقييم")

    average = sum(m.net_salary_da for m in valid_months) // 3
    limit = average // 3
    existing = sum(
        c.amount_da for c in commitments
        if c.confirmed and c.amount_da > 0
    )
    total = existing + proposed_installment_da
    warning = max(0, total - limit)

    ratio = (total * 100.0 / average) if average else (100.0 if total else 0.0)
    if warning > 0:
        assessment, label = "exceeds_capacity", "يتجاوز القدرة"
    elif limit and total >= limit * 0.85:
        assessment, label = "review", "يحتاج مراجعة"
    else:
        assessment, label = "suitable", "مناسب"
    return AffordabilityResult(
        average_net_salary_da=average,
        one_third_limit_da=limit,
        existing_commitments_da=existing,
        proposed_installment_da=proposed_installment_da,
        total_with_proposal_da=total,
        capacity_before_proposal_da=limit - existing,
        # Capacity left *after* the proposed installment, so the figure
        # shown to the owner already accounts for the new commitment.
        remaining_capacity_da=limit - total,
        exceeds_one_third=warning > 0,
        warning_da=warning,
        months_used=tuple(m.month for m in valid_months),
        debt_ratio_percent=round(ratio, 2),
        assessment=assessment,
        assessment_label_ar=label,
    )
