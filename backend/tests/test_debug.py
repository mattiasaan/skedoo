"""GET /debug/ocr: solo con il token della settimana, che cambia da solo ogni 7 giorni (app/debug.py)."""
import json

from app import debug

WEEK = debug.PERIOD_SECONDS


def write(data_dir, name, payload):
  folder = data_dir / "dati-bacheca"
  folder.mkdir(exist_ok=True)
  (folder / name).write_text(json.dumps(payload), encoding="utf-8")


def test_token_changes_every_seven_days_and_depends_on_the_secret(settings, monkeypatch):
  start = 1_000 * WEEK  # inizio di un periodo
  token = debug.debug_token(start)
  assert debug.debug_token(start + WEEK - 1) == token  # stesso periodo
  assert debug.debug_token(start + WEEK) != token  # periodo dopo: token nuovo
  assert debug.expires_at(start).timestamp() == start + WEEK
  monkeypatch.setattr(settings, "jwt_secret", "un-altro-segreto-lungo-almeno-trentadue-caratteri")
  assert debug.debug_token(start) != token  # senza JWT_SECRET non si calcola


def test_without_the_right_token_it_looks_like_a_missing_page(client):
  missing = client.get("/non-esiste")
  for response in (client.get("/debug/ocr"), client.get("/debug/ocr?token=sbagliato"),
                   client.get("/debug/ocr", headers={"X-Debug-Token": "sbagliato"})):
    assert response.status_code == 404 and response.json() == missing.json()


def test_returns_worker_status_ocr_report_and_what_users_see(client, data_dir):
  write(data_dir, "data.json", {"affidabilita_minima": "alta", "giorni": [{"data_iso": "2026-11-17"}]})
  write(data_dir, "ocr-report.json", {"esito": "1 giorni salvati, 0 immagini non lette", "comunicazioni": []})
  token = debug.debug_token()

  body = client.get("/debug/ocr", headers={"X-Debug-Token": token}).json()
  assert body["mostrato"]["contenuto"]["giorni"][0]["data_iso"] == "2026-11-17"
  assert body["rapporto"]["contenuto"]["esito"].startswith("1 giorni")
  assert body["worker"] == {"file": "worker.json", "errore": "file non ancora scritto dal worker"}
  assert body["token_valido_fino_al"] == debug.expires_at().isoformat(timespec="seconds")

  response = client.get(f"/debug/ocr?token={token}")  # dal browser
  assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
