"""Stampa il token di GET /debug/ocr valido questa settimana (cambia da solo ogni 7 giorni, vedi app/debug.py).

Sul Pi, dalla cartella deploy:

    docker compose exec api python -m scripts.debug_token
"""
import os
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.debug import debug_token, expires_at


def main() -> int:
  token = debug_token()
  # nel container c'è ALLOWED_HOSTS (di solito = API_DOMAIN, vedi deploy/compose.yaml)
  domain = (os.getenv("ALLOWED_HOSTS") or "API_DOMAIN").split(",")[0].strip()
  until = expires_at().astimezone(ZoneInfo(get_settings().timezone))
  print(f"Token di debug dell'OCR, valido fino al {until:%d/%m/%Y alle %H:%M}:\n\n  {token}\n")
  print("Con curl (consigliato: il token non finisce nel log delle richieste):\n")
  print(f'  curl -s -H "X-Debug-Token: {token}" https://{domain}/debug/ocr\n')
  print("Dal browser:\n")
  print(f"  https://{domain}/debug/ocr?token={token}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
