import os
import time
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, request, render_template, jsonify, session

from auth import verify_google_credential, current_user_email, is_admin, is_editor, login_required, admin_required
from secrets import (
    ensure_secret,
    read_store,
    write_store,
    validate_record_id,
    normalize_store,
    get_record_obj,
    get_current_version_obj,
    bump_version,
    fmt_utc,
)
from audit import audit_event

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

app = Flask(
    __name__,
    template_folder=os.path.join(BASE_DIR, "templates"),
    static_folder=os.path.join(BASE_DIR, "front"),
    static_url_path="/front",
)

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT")
SECRET_ID = os.environ.get("SECRET_ID", "etl-credentials-general")
SECRET_LOCATION = os.environ.get("SECRET_LOCATION", "europe-southwest1")

GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "")

# Sesión Flask (en prod debe ser SIEMPRE fija y secreta)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-only-change-me")

EDIT_TTL_SECONDS = 10 * 60  # 10 minutos


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _set_edit_session(record_id: str):
    session["editing_id"] = record_id
    session["editing_until"] = int(time.time()) + EDIT_TTL_SECONDS


def _clear_edit_session():
    session.pop("editing_id", None)
    session.pop("editing_until", None)


def _is_edit_session_valid(record_id: str) -> bool:
    eid = session.get("editing_id")
    until = session.get("editing_until", 0)
    now = int(time.time())
    return bool(eid == record_id and now <= int(until))


def _can_edit(email: str | None, rec: dict) -> bool:
    if not email:
        return False
    if is_admin(email) or is_editor(email):
        return True
    owner = (rec.get("created_by") or "").lower()
    return bool(owner and owner == email.lower())


def _can_view(email: str | None, rec: dict) -> bool:
    # En este proyecto: ver credenciales == permiso de edición
    return _can_edit(email, rec)


@app.get("/")
def home():
    return render_template("index.html", google_client_id=GOOGLE_CLIENT_ID)


@app.get("/api/me")
def me():
    email = current_user_email()
    return jsonify(
        {
            "ok": True,
            "authenticated": bool(email),
            "email": email,
            "is_admin": is_admin(email),
            "is_editor": is_editor(email),
        }
    )


@app.post("/auth/google")
def auth_google():
    if not GOOGLE_CLIENT_ID:
        return jsonify({"ok": False, "error": "GOOGLE_CLIENT_ID no configurado"}), 500

    body = request.get_json(silent=True) or {}
    credential = body.get("credential")
    if not credential:
        return jsonify({"ok": False, "error": "Falta credential"}), 400

    ok, result = verify_google_credential(credential, GOOGLE_CLIENT_ID)
    if not ok:
        return jsonify({"ok": False, "error": result}), 401

    email = result.lower()
    session["email"] = email
    _clear_edit_session()

    audit_event("login", email, None, {"method": "google"})
    return jsonify({"ok": True, "email": email, "is_admin": is_admin(email), "is_editor": is_editor(email)})


@app.post("/logout")
def logout():
    email = current_user_email()
    session.clear()
    if email:
        audit_event("logout", email, None, {})
    return jsonify({"ok": True})


@app.post("/api/edit/clear")
@login_required
def clear_edit():
    _clear_edit_session()
    return jsonify({"ok": True})


def _load_store_or_503():
    if not PROJECT_ID:
        return None, None, (jsonify({"ok": False, "error": "PROJECT_ID no detectado"}), 500)

    try:
        secret_name = ensure_secret(PROJECT_ID, SECRET_ID, SECRET_LOCATION)
        store = read_store(secret_name)
        store = normalize_store(store)
        return secret_name, store, None
    except Exception as e:
        return None, None, (jsonify({"ok": False, "error": f"Error accediendo a Secret Manager | {e}"}), 503)


@app.get("/api/records")
@login_required
def list_records():
    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    email = current_user_email()
    include_disabled = (request.args.get("include_disabled") == "1")

    out = []
    for rid, rec in (store.get("records") or {}).items():
        if not isinstance(rec, dict):
            continue

        enabled = bool(rec.get("enabled", True))
        if (not include_disabled) and (not enabled):
            continue

        cur = get_current_version_obj(rec)
        out.append(
            {
                "id": rid,
                "AAP": (cur or {}).get("AAP", ""),
                "description": (cur or {}).get("description", ""),
                "created_by": rec.get("created_by", ""),
                "created_at_utc": fmt_utc(rec.get("created_at_utc", "")),
                "updated_by": (cur or {}).get("updated_by", rec.get("updated_by", "")),
                "updated_at_utc": fmt_utc((cur or {}).get("updated_at_utc", rec.get("updated_at_utc", ""))),
                "version": int(rec.get("current_version", 1) or 1),
                "enabled": enabled,
            }
        )

    out.sort(key=lambda x: x.get("updated_at_utc", ""), reverse=True)
    return jsonify(
        {
            "ok": True,
            "records": out,
            "secret": SECRET_ID,
            "region": SECRET_LOCATION,
            "include_disabled": include_disabled,
        }
    )


@app.get("/api/records/<record_id>")
@login_required
def get_record(record_id: str):
    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    rec = get_record_obj(store, record_id)
    if not rec:
        return jsonify({"ok": False, "error": f"No existe el ID: {record_id}"}), 404

    email = current_user_email()
    if not _can_view(email, rec):
        return jsonify({"ok": False, "error": "No autorizado para ver/editar este registro"}), 403

    # Si está deshabilitado, solo admin/editor pueden abrirlo para editar/ver
    if not bool(rec.get("enabled", True)) and not (is_admin(email) or is_editor(email)):
        return jsonify({"ok": False, "error": "Registro deshabilitado: solo admin/editor"}), 403

    cur = get_current_version_obj(rec) or {}

    # Marca sesión de edición (para forzar edición SOLO desde botón Editar)
    _set_edit_session(record_id)

    payload = {
        "id": record_id,
        "AAP": cur.get("AAP", ""),
        "user": cur.get("user", ""),
        "password": cur.get("password", ""),
        "description": cur.get("description", ""),
        "enabled": bool(rec.get("enabled", True)),
        "current_version": int(rec.get("current_version", 1) or 1),
        "created_by": rec.get("created_by", ""),
        "created_at_utc": fmt_utc(rec.get("created_at_utc", "")),
        "updated_by": cur.get("updated_by", ""),
        "updated_at_utc": fmt_utc(cur.get("updated_at_utc", "")),
    }

    audit_event("open_for_edit", email, record_id, {"current_version": payload["current_version"]})
    return jsonify({"ok": True, "record": payload})


@app.post("/api/records")
@login_required
def upsert_record():
    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    data = request.get_json(silent=True) or {}
    record_id = (data.get("id") or "").strip()
    AAP = (data.get("AAP") or "").strip()
    user = (data.get("user") or "").strip()
    password = (data.get("password") or "").strip()
    description = (data.get("description") or "").strip()

    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400
    if not AAP:
        return jsonify({"ok": False, "error": "AAP es obligatorio."}), 400
    if not user:
        return jsonify({"ok": False, "error": "user es obligatorio."}), 400
    if not password:
        return jsonify({"ok": False, "error": "password es obligatorio."}), 400

    email = current_user_email()
    now = _now_utc_iso()

    rec = get_record_obj(store, record_id)

    # Si existe: obligar sesión de edición válida
    if isinstance(rec, dict):
        if not _is_edit_session_valid(record_id):
            return (
                jsonify(
                    {
                        "ok": False,
                        "error": "El ID ya existe. Para modificarlo debes usar el botón 'Editar' en la pestaña Registros.",
                    }
                ),
                409,
            )

        if not _can_edit(email, rec):
            return jsonify({"ok": False, "error": "No autorizado para editar este registro"}), 403

        # Si está deshabilitado: solo admin/editor pueden crear nuevas versiones
        if not bool(rec.get("enabled", True)) and not (is_admin(email) or is_editor(email)):
            return jsonify({"ok": False, "error": "Registro deshabilitado: solo admin/editor"}), 403

    else:
        # Nuevo registro
        rec = {
            "id": record_id,
            "enabled": True,
            "created_by": (email or "").lower(),
            "created_at_utc": now,
            "current_version": 0,
            "versions": [],
        }
        store.setdefault("records", {})
        store["records"][record_id] = rec

    # Crear nueva versión
    next_v = bump_version(rec)
    version_obj = {
        "version": next_v,
        "AAP": AAP,
        "user": user,
        "password": password,
        "description": description,
        "updated_by": (email or "").lower(),
        "updated_at_utc": now,
        "action": "upsert" if next_v > 1 else "create",
    }
    rec.setdefault("versions", []).append(version_obj)
    rec["current_version"] = next_v
    rec["updated_by"] = (email or "").lower()
    rec["updated_at_utc"] = now

    try:
        version_name = write_store(secret_name, store)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Error guardando en Secret Manager | {e}"}), 503

    audit_event("save", email, record_id, {"new_current_version": next_v})

    # Limpia modo edición al guardar
    _clear_edit_session()

    return jsonify({"ok": True, "message": "Registro guardado", "store_version": version_name, "current_version": next_v})


@app.get("/api/records/<record_id>/versions")
@login_required
def list_versions(record_id: str):
    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    rec = get_record_obj(store, record_id)
    if not rec:
        return jsonify({"ok": False, "error": f"No existe el ID: {record_id}"}), 404

    email = current_user_email()
    if not _can_view(email, rec):
        return jsonify({"ok": False, "error": "No autorizado"}), 403

    current_v = int(rec.get("current_version", 1) or 1)
    versions = rec.get("versions") or []
    out = []
    for v in versions:
        if not isinstance(v, dict):
            continue
        out.append(
            {
                "version": int(v.get("version", 0) or 0),
                "AAP": v.get("AAP", ""),
                "description": v.get("description", ""),
                "updated_by": v.get("updated_by", ""),
                "updated_at_utc": fmt_utc(v.get("updated_at_utc", "")),
                "is_current": int(v.get("version", 0) or 0) == current_v,
            }
        )

    out.sort(key=lambda x: x["version"], reverse=True)

    return jsonify(
        {
            "ok": True,
            "id": record_id,
            "enabled": bool(rec.get("enabled", True)),
            "current_version": current_v,
            "versions": out,
        }
    )


@app.post("/api/records/<record_id>/restore")
@login_required
def restore_version(record_id: str):
    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    body = request.get_json(silent=True) or {}
    target_version = int(body.get("version") or 0)
    if target_version <= 0:
        return jsonify({"ok": False, "error": "Versión inválida"}), 400

    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    rec = get_record_obj(store, record_id)
    if not rec:
        return jsonify({"ok": False, "error": f"No existe el ID: {record_id}"}), 404

    email = current_user_email()
    if not _can_edit(email, rec):
        return jsonify({"ok": False, "error": "No autorizado para restaurar"}), 403

    versions = rec.get("versions") or []
    found = None
    for v in versions:
        if isinstance(v, dict) and int(v.get("version", 0) or 0) == target_version:
            found = v
            break
    if not found:
        return jsonify({"ok": False, "error": f"No existe la versión {target_version}"}), 404

    now = _now_utc_iso()
    next_v = bump_version(rec)
    new_v = {
        "version": next_v,
        "AAP": found.get("AAP", ""),
        "user": found.get("user", ""),
        "password": found.get("password", ""),
        "description": found.get("description", ""),
        "updated_by": (email or "").lower(),
        "updated_at_utc": now,
        "action": "restore",
        "restore_from_version": target_version,
    }
    rec.setdefault("versions", []).append(new_v)
    rec["current_version"] = next_v
    rec["updated_by"] = (email or "").lower()
    rec["updated_at_utc"] = now

    try:
        version_name = write_store(secret_name, store)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Error guardando en Secret Manager | {e}"}), 503

    audit_event("restore", email, record_id, {"restore_from": target_version, "new_current_version": next_v})

    return jsonify({"ok": True, "message": "Versión restaurada (creó nueva versión actual)", "store_version": version_name, "current_version": next_v})


@app.post("/api/records/<record_id>/disable")
@admin_required
def disable_record(record_id: str):
    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    rec = get_record_obj(store, record_id)
    if not rec:
        return jsonify({"ok": False, "error": f"No existe el ID: {record_id}"}), 404

    email = current_user_email()
    rec["enabled"] = False
    rec["disabled_by"] = (email or "").lower()
    rec["disabled_at_utc"] = _now_utc_iso()

    try:
        version_name = write_store(secret_name, store)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Error guardando en Secret Manager | {e}"}), 503

    audit_event("disable", email, record_id, {})
    return jsonify({"ok": True, "message": "Registro deshabilitado", "store_version": version_name})


@app.post("/api/records/<record_id>/enable")
@admin_required
def enable_record(record_id: str):
    err_msg = validate_record_id(record_id)
    if err_msg:
        return jsonify({"ok": False, "error": err_msg}), 400

    secret_name, store, err = _load_store_or_503()
    if err:
        return err

    rec = get_record_obj(store, record_id)
    if not rec:
        return jsonify({"ok": False, "error": f"No existe el ID: {record_id}"}), 404

    email = current_user_email()
    rec["enabled"] = True
    rec["enabled_by"] = (email or "").lower()
    rec["enabled_at_utc"] = _now_utc_iso()

    try:
        version_name = write_store(secret_name, store)
    except Exception as e:
        return jsonify({"ok": False, "error": f"Error guardando en Secret Manager | {e}"}), 503

    audit_event("enable", email, record_id, {})
    return jsonify({"ok": True, "message": "Registro habilitado", "store_version": version_name})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8080, debug=False)
