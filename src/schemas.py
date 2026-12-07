from typing import Literal
from pydantic import BaseModel, Field, field_validator


EscalationCode = Literal[
    "OUT_OF_POLICY",
    "MISSING_INFO",
    "ANGRY_OR_LEGAL",
    "EXCEPTION_REQUEST",
    "ABOVE_THRESHOLD",
    "SYSTEM_FAILURE",
]

DecisionAction = Literal[
    "APPROVE",
    "REJECT",
    "CLARIFY",
    "ESCALATE",
    "ANSWER_POLICY",
    "GREETING",
]


class ExtractedMessage(BaseModel):
    language: Literal["ar", "en"] = Field(
        description="Primary language of the customer message: 'ar' for Arabic (any dialect), 'en' for English."
    )
    intent: Literal[
        "return_request",
        "refund_status",
        "policy_question",
        "greeting",
        "other",
    ] = Field(description="Customer's main intent.")
    order_id: str | None = Field(
        default=None,
        description="Normalized order ID like 'KSA-1001' if mentioned, else null.",
    )
    item_condition: Literal[
        "unworn_with_tags",
        "used_or_washed",
        "damaged_or_wrong",
        "unknown",
    ] = Field(
        default="unknown",
        description="Reported physical condition of the item.",
    )
    is_angry_or_legal: bool = Field(
        default=False,
        description="True if customer uses angry/abusive language, threatens legal action, consumer protection (وزارة التجارة), or chargeback.",
    )
    is_exception_request: bool = Field(
        default=False,
        description="True if customer explicitly asks for a policy exception, special approval, or to speak with a human/manager.",
    )
    mentions_damaged_or_wrong: bool = Field(
        default=False,
        description="True if customer reports the item arrived damaged, defective, torn, or wrong item/size sent by store.",
    )
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)

    @field_validator("order_id", mode="before")
    @classmethod
    def normalize_order_id(cls, v: str | None) -> str | None:
        if not v or not isinstance(v, str):
            return None
        cleaned = v.strip().upper().replace("#", "").replace(" ", "-")
        if cleaned in {"NULL", "NONE", "N/A", ""}:
            return None
        return cleaned


class PolicyDecision(BaseModel):
    action: DecisionAction
    language: Literal["ar", "en"]
    reply_text: str
    rule_ids: list[str] = Field(default_factory=list)
    escalation_code: EscalationCode | None = None
    escalation_id: int | None = None
    order_id: str | None = None
    model_used: str | None = None
