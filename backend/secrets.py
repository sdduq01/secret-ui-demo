import json
from datetime import datetime, timezone

from google.cloud import secretmanager
from google.api_core.exceptions import NotFound

client = secretmanager.SecretManagerServiceClient()


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def fmt_utc(ts: str) -> str:
    """
    Convierte ISO8601 (ej: 2025-12-19T00:54:40.645999+00:00)
    a 'YYYY-MM-DD HH:MM:SS' (UTC).
    """
    if not ts:
        return ""
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return ts.replace("T", " ").split(".")[0].split("+")[0]


def validate_record_id(record_id: str) -> str | None:
    if not record_id:
        return "El identificador (id) es obligatorio."
    rid = record_id.strip()
    if rid.isdigit():
        return "El identificador no puede ser solo numérico."
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
    if any(ch not in allowed for ch in rid):
        return "El identificador solo puede tener letras, números, guion (-) y guion bajo (_)."
    return None


def ensure_secret(project_id: str, secret_id: str, location: str) -> str:
    parent = f"projects/{project_id}"
    secret_name = f"{parent}/secrets/{secret_id}"
    try:
        client.get_secret(request={"name": secret_name})
        return secret_name
    except NotFound:
        secret = client.create_secret(
            request={
                "parent": parent,
                "secret_id": secret_id,
                "secret": {
                    "replication": {"user_managed": {"replicas": [{"location": location}]}}
                },
            }
        )
        return secret.name


def read_store(secret_name: str) -> dict:
    version_name = f"{secret_name}/versions/latest"
    try:
        resp = client.access_secret_version(request={"name": version_name})
        raw = resp.payload.data.decode("utf-8") if resp.payload and resp.payload.data else ""
    except NotFound:
        raw = ""

    if not raw.strip():
        return {"meta": {"schema_version": 3, "updated_at_utc": _now_utc_iso()}, "records": {}}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"meta": {"schema_version": 3, "updated_at_utc": _now_utc_iso()}, "records": {}}

    if not isinstance(data, dict):
        return {"meta": {"schema_version": 3, "updated_at_utc": _now_utc_iso()}, "records": {}}

    return data


def write_store(secret_name: str, store: dict) -> str:
    store.setdefault("meta", {})
    store["meta"]["schema_version"] = 3
    store["meta"]["updated_at_utc"] = _now_utc_iso()

    payload = json.dumps(store, ensure_ascii=False)
    version = client.add_secret_version(
        request={"parent": secret_name, "payload": {"data": payload.encode("utf-8")}}
    )
    return version.name


def normalize_store(store: dict) -> dict:
    """
    Protege contra estructuras viejas o corruptas que suelen causar:
    'string indices must be integers, not str'
    """
    if not isinstance(store, dict):
        return {"meta": {"schema_version": 3, "updated_at_utc": _now_utc_iso()}, "records": {}}

    store.setdefault("meta", {})
    store.setdefault("records", {})

    if not isinstance(store["records"], dict):
        store["records"] = {}

    # Normaliza cada record
    fixed_records = {}
    for rid, rec in store["records"].items():
        if not isinstance(rec, dict):
            continue

        rec.setdefault("id", rid)
        rec.setdefault("enabled", True)
        rec.setdefault("created_by", rec.get("created_by", ""))
        rec.setdefault("created_at_utc", rec.get("created_at_utc", _now_utc_iso()))

        # MIGRACIÓN: si no existe 'versions' pero hay campos planos user/password/AAP
        if "versions" not in rec:
            maybe_flat = any(k in rec for k in ("AAP", "user", "password", "description"))
            if maybe_flat:
                v = {
                    "version": 1,
                    "AAP": rec.get("AAP", ""),
                    "user": rec.get("user", ""),
                    "password": rec.get("password", ""),
                    "description": rec.get("description", ""),
                    "updated_by": rec.get("updated_by", rec.get("created_by", "")),
                    "updated_at_utc": rec.get("updated_at_utc", rec.get("created_at_utc", _now_utc_iso())),
                    "action": "migrated",
                }
                rec["versions"] = [v]
                rec["current_version"] = 1

        rec.setdefault("versions", [])
        if not isinstance(rec["versions"], list):
            rec["versions"] = []

        # Normaliza versiones
        norm_versions = []
        for v in rec["versions"]:
            if not isinstance(v, dict):
                continue
            v.setdefault("version", 0)
            v.setdefault("AAP", "")
            v.setdefault("user", "")
            v.setdefault("password", "")
            v.setdefault("description", "")
            v.setdefault("updated_by", "")
            v.setdefault("updated_at_utc", "")
            norm_versions.append(v)
        rec["versions"] = norm_versions

        # current_version coherente
        cv = rec.get("current_version")
        if not isinstance(cv, int):
            try:
                cv = int(cv or 0)
            except Exception:
                cv = 0
        if cv <= 0 and rec["versions"]:
            cv = max(int(v.get("version", 0) or 0) for v in rec["versions"])
        if cv <= 0:
            cv = 1 if rec["versions"] else 0
        rec["current_version"] = cv

        fixed_records[rid] = rec

    store["records"] = fixed_records
    store["meta"]["schema_version"] = 3
    store["meta"]["updated_at_utc"] = _now_utc_iso()
    return store


def get_record_obj(store: dict, record_id: str) -> dict | None:
    recs = store.get("records") if isinstance(store, dict) else None
    if not isinstance(recs, dict):
        return None
    rec = recs.get(record_id)
    return rec if isinstance(rec, dict) else None


def get_current_version_obj(rec: dict) -> dict | None:
    if not isinstance(rec, dict):
        return None
    cv = int(rec.get("current_version", 0) or 0)
    versions = rec.get("versions") or []
    if not isinstance(versions, list) or not versions:
        return None
    # busca exacto
    for v in versions:
        if isinstance(v, dict) and int(v.get("version", 0) or 0) == cv:
            return v
    # fallback: mayor
    best = None
    best_n = -1
    for v in versions:
        if not isinstance(v, dict):
            continue
        n = int(v.get("version", 0) or 0)
        if n > best_n:
            best_n = n
            best = v
    return best


def bump_version(rec: dict) -> int:
    versions = rec.get("versions") or []
    mx = 0
    for v in versions:
        if not isinstance(v, dict):
            continue
        try:
            mx = max(mx, int(v.get("version", 0) or 0))
        except Exception:
            pass
    return mx + 1
