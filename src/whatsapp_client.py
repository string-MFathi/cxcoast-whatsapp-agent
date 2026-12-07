import logging
import httpx
from src.config import settings

logger = logging.getLogger(__name__)


def send_whatsapp_text(to_phone: str, text: str) -> dict:
    """Sends a free-form text reply via Meta WhatsApp Cloud API."""
    if not settings.META_ACCESS_TOKEN or not settings.META_PHONE_NUMBER_ID:
        raise RuntimeError("Missing META_ACCESS_TOKEN or META_PHONE_NUMBER_ID in .env")

    url = (
        f"https://graph.facebook.com/{settings.META_GRAPH_VERSION}/"
        f"{settings.META_PHONE_NUMBER_ID}/messages"
    )
    headers = {
        "Authorization": f"Bearer {settings.META_ACCESS_TOKEN}",
        "Content-Type": "application/json",
    }
    payload = {
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": to_phone,
        "type": "text",
        "text": {"preview_url": False, "body": text},
    }

    with httpx.Client(timeout=15.0) as client:
        response = client.post(url, headers=headers, json=payload)
        if response.status_code >= 400:
            logger.error("Meta API error %s: %s", response.status_code, response.text)
            response.raise_for_status()
        return response.json()
