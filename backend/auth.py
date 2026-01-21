import os
from functools import wraps

from flask import jsonify, session
from google.oauth2 import id_token
from google.auth.transport import requests as grequests

ADMIN_EMAILS = {e.strip().lower() for e in (os.environ.get("ADMIN_EMAILS", "").split(",")) if e.strip()}
EDITOR_EMAILS = {e.strip().lower() for e in (os.environ.get("EDITOR_EMAILS", "").split(",")) if e.strip()}


def current_user_email() -> str | None:
    return session.get("email")


def is_admin(email: str | None) -> bool:
    return bool(email and email.lower() in ADMIN_EMAILS)


def is_editor(email: str | None) -> bool:
    # Admin cuenta como editor implícitamente
    return bool(email and (email.lower() in EDITOR_EMAILS or is_admin(email)))


def login_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not current_user_email():
            return jsonify({"ok": False, "error": "No autenticado"}), 401
        return fn(*args, **kwargs)

    return wrapper


def admin_required(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        email = current_user_email()
        if not email:
            return jsonify({"ok": False, "error": "No autenticado"}), 401
        if not is_admin(email):
            return jsonify({"ok": False, "error": "No autorizado (solo admin)"}), 403
        return fn(*args, **kwargs)

    return wrapper


def verify_google_credential(credential: str, google_client_id: str) -> tuple[bool, str]:
    """
    Retorna (ok, email|error)
    """
    try:
        req = grequests.Request()
        claims = id_token.verify_oauth2_token(credential, req, google_client_id)
    except Exception:
        return False, "Token inválido"

    email = (claims.get("email") or "").lower()
    email_verified = claims.get("email_verified", False)

    if not email or not email_verified:
        return False, "Email no verificado"

    return True, email
