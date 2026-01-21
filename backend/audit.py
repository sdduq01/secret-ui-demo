import json
import logging
from datetime import datetime, timezone

logging.basicConfig(level=logging.INFO)


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def audit_event(action: str, email: str | None, record_id: str | None, details: dict):
    """
    Log estructurado (Cloud Run/Cloud Logging lo captura automáticamente).
    Más adelante lo podemos enviar a BigQuery o Cloud Logging con labels.
    """
    payload = {
        "ts_utc": _now_utc_iso(),
        "action": action,
        "email": (email or "").lower(),
        "record_id": record_id,
        "details": details or {},
    }
    logging.info(json.dumps(payload, ensure_ascii=False))
