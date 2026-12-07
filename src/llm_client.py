import json
import logging
import re
import time
import httpx
from pydantic import ValidationError
from src.config import settings
from src.schemas import ExtractedMessage

logger = logging.getLogger(__name__)


class LLMExtractionError(Exception):
    """Raised when all configured LLM models fail to produce a valid ExtractedMessage."""


EXTRACTION_SYSTEM_PROMPT = """You are a strict structured-data extractor for Demo Store KSA (clothing & footwear store in Saudi Arabia).
Your ONLY job is to read the customer's WhatsApp message (which may be in Gulf/Saudi Arabic, Egyptian Arabic, MSA, or English) and return ONE valid JSON object matching this exact schema:

{
  "language": "ar" | "en",
  "intent": "return_request" | "refund_status" | "policy_question" | "greeting" | "other",
  "order_id": string or null (normalize formats like "ksa 1001" or "#KSA-1001" to "KSA-1001"),
  "item_condition": "unworn_with_tags" | "used_or_washed" | "damaged_or_wrong" | "unknown",
  "is_angry_or_legal": boolean,
  "is_exception_request": boolean,
  "mentions_damaged_or_wrong": boolean,
  "confidence": number between 0.0 and 1.0
}

Rules:
1. Do NOT make policy decisions and do NOT generate a customer reply. Output ONLY raw JSON.
2. Detect language from the customer's message ('ar' if Arabic script or Arabizi Arabic, 'en' if English).
3. Set is_angry_or_legal=true if the user expresses strong anger, insults, accusations of scam/fraud (نصابين/حرامية), threatens legal action, lawyer, Ministry of Commerce (وزارة التجارة), consumer protection, social media exposure, or bank chargeback.
4. Set is_exception_request=true if the user explicitly asks to bypass policy (e.g., "سوي لي استثناء", "make an exception", "even though it passed 14 days") OR explicitly asks to speak with a human agent/manager ("حولني لموظف", "talk to a human").
5. Set mentions_damaged_or_wrong=true (and item_condition="damaged_or_wrong") if the item arrived torn, broken, defective, stained, or wrong product/size shipped by mistake.
6. Set item_condition="unworn_with_tags" if the user says it is new, unused, unworn, unwashed, with tags/box ("جديد ببطاقاته", "ما لبسته", "unworn with tags").
7. Set item_condition="used_or_washed" if the user says they wore it, washed it, or removed tags ("لبسته", "غسلته", "شلت التاق", "washed", "worn", "no tags").
8. If the user only provides a follow-up answer (like an order ID or confirming item condition) when previous context is provided, keep intent="return_request".
"""


def _strip_and_parse_json(raw_text: str) -> dict:
    cleaned = re.sub(r"<think>.*?</think>", "", raw_text, flags=re.DOTALL | re.IGNORECASE).strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"No JSON object found in model output: {cleaned[:120]}")
    return json.loads(cleaned[start : end + 1])


def _get_model_chain() -> list[str]:
    chain: list[str] = []
    if settings.LLM_MODEL:
        chain.append(settings.LLM_MODEL)
    for m in settings.LLM_FALLBACK_MODELS:
        if m and m not in chain:
            chain.append(m)
    if not chain:
        chain.append("auto")
    return chain


def extract_message_fields(
    user_text: str,
    previous_state: dict | None = None,
) -> tuple[ExtractedMessage, str]:
    if not settings.LLM_API_KEY:
        raise LLMExtractionError("LLM_API_KEY / FREELM_API_KEY is missing.")

    context_note = ""
    if previous_state and previous_state.get("status") == "active":
        context_note = (
            f"\nPrevious conversation context: "
            f"intent={previous_state.get('intent')}, "
            f"order_id={previous_state.get('order_id')}, "
            f"item_condition={previous_state.get('item_condition')}, "
            f"clarifying_questions_asked={previous_state.get('clarifying_questions_count', 0)}"
        )

    url = f"{settings.LLM_BASE_URL}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.LLM_API_KEY}",
        "Content-Type": "application/json",
    }

    errors: list[str] = []
    chain = _get_model_chain()
    for attempt in range(2):
      saw_429 = False
      for model_id in chain:
          payload = {
              "model": model_id,
              "temperature": 0.0,
              "max_tokens": 1024,
              "messages": [
                  {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                  {"role": "user", "content": f"Customer message:\n{user_text}{context_note}"},
              ],
          }
          try:
              with httpx.Client(timeout=settings.LLM_TIMEOUT_SECONDS) as client:
                  resp = client.post(url, headers=headers, json=payload)
                  if resp.status_code == 429:
                      saw_429 = True
                  resp.raise_for_status()
                  body = resp.json()

              content = body["choices"][0]["message"]["content"]
              parsed = _strip_and_parse_json(content)
              extracted = ExtractedMessage.model_validate(parsed)
              actual_model = body.get("model") or model_id
              logger.info("LLM extraction succeeded with model=%s (requested=%s)", actual_model, model_id)
              return extracted, actual_model
          except (httpx.HTTPError, KeyError, IndexError, ValueError, json.JSONDecodeError, ValidationError) as exc:
              logger.warning("Model '%s' failed extraction: %s", model_id, exc)
              errors.append(f"{model_id}: {exc}")
      if saw_429 and attempt == 0:
          time.sleep(4.0)
      else:
          break

    raise LLMExtractionError("All models failed extraction: " + " | ".join(errors))
