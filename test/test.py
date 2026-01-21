import os
import json
from google.cloud import secretmanager


def read_latest_store(project_id: str, secret_id: str) -> dict:
    client = secretmanager.SecretManagerServiceClient()
    name = f"projects/{project_id}/secrets/{secret_id}/versions/latest"
    resp = client.access_secret_version(request={"name": name})
    raw = resp.payload.data.decode("utf-8")
    return json.loads(raw)


def main():
    project_id = os.environ.get("GOOGLE_CLOUD_PROJECT") or os.environ.get("GCP_PROJECT")
    secret_id = os.environ.get("SECRET_ID", "etl-credentials-general")

    if not project_id:
        raise SystemExit("ERROR: No se detectó GOOGLE_CLOUD_PROJECT. Ej: export GOOGLE_CLOUD_PROJECT=$(gcloud config get-value project 2>/dev/null)")

    store = read_latest_store(project_id, secret_id)
    records = (store.get("records") or {})

    if not isinstance(records, dict) or len(records) == 0:
        print("No hay registros en 'records'.")
        return

    print(f"Secret: {secret_id}")
    print(f"Total records: {len(records)}\n")

    # Orden por ID para salida estable
    for rid in sorted(records.keys()):
        rec = records.get(rid) or {}
        user = rec.get("user", "")
        password = rec.get("password", "")
        print(f"ID: {rid}")
        print(f"  user: {user}")
        print(f"  password: {password}")
        print("-" * 50)


if __name__ == "__main__":
    main()
