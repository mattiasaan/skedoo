"""Endpoint privato per il debug delle variazioni lette dall'OCR: GET /debug/ocr.

Risponde solo a chi ha il token della settimana, che il backend ricava da JWT_SECRET e cambia da solo ogni 7 giorni
(nessun file da salvare, uguale dopo un riavvio). Per leggerlo, sul Pi:

    docker compose exec api python -m scripts.debug_token

Senza il token giusto risponde come un indirizzo che non esiste (404). Il token va nell'header X-Debug-Token
(oppure, dal browser, in ?token=..., che però finisce nel log delle richieste dell'API).

Restituisce i tre file che il worker scrive nel volume dei dati (l'API li legge soltanto):
- `worker`: com'è andato l'ultimo giro (bacheca, OCR, errori), da run_periodic.py;
- `rapporto`: ogni immagine letta dall'OCR con la lettura completa, l'affidabilità di ogni voce, se Skedoo la mostra o
  perché no (sotto la soglia BACHECA_OCR_MIN_AFFIDABILITA, data incerta, comunicazione più recente, giorno passato) e
  gli errori, da ocr_changes.py;
- `mostrato`: il file delle variazioni che legge GET /changes, cioè quello che vedono gli utenti.
Non contiene dati degli utenti: solo quello che c'è scritto sui cartelloni della bacheca.
"""
import base64
import hashlib
import hmac
import json
import time
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Header, Query
from starlette.exceptions import HTTPException

from .config import get_settings

PERIOD_SECONDS = 7 * 24 * 3600
FILES = {"worker": "worker.json", "rapporto": "ocr-report.json", "mostrato": "data.json"}

router = APIRouter(prefix="/debug", include_in_schema=False)


def period(now: float | None = None) -> int:
  """Numero della settimana del token (periodi di 7 giorni dal 1° gennaio 1970, UTC)."""
  return int((time.time() if now is None else now) // PERIOD_SECONDS)


def debug_token(now: float | None = None) -> str:
  """Il token valido in questo periodo: HMAC di JWT_SECRET, diverso da ogni token di accesso."""
  mac = hmac.new(get_settings().jwt_secret.encode(), f"skedoo-debug-ocr:{period(now)}".encode(), hashlib.sha256)
  return base64.urlsafe_b64encode(mac.digest()).rstrip(b"=").decode()


def expires_at(now: float | None = None) -> datetime:
  return datetime.fromtimestamp((period(now) + 1) * PERIOD_SECONDS, timezone.utc)


def _read(path: Path) -> dict:
  try:
    modified = datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(timespec="seconds")
    return {"file": path.name, "modificato_il": modified, "contenuto": json.loads(path.read_text(encoding="utf-8"))}
  except FileNotFoundError:
    return {"file": path.name, "errore": "file non ancora scritto dal worker"}
  except (OSError, ValueError) as exc:
    return {"file": path.name, "errore": f"file non leggibile: {exc.__class__.__name__}"}


@router.get("/ocr")
def ocr_debug(token: str | None = Query(None), x_debug_token: str | None = Header(None)):
  given = (x_debug_token or token or "").encode()
  if not hmac.compare_digest(given, debug_token().encode()):
    raise HTTPException(404)  # come un indirizzo che non esiste: non si scopre nemmeno che c'è
  folder = get_settings().data_dir / "dati-bacheca"
  return {
    "token_valido_fino_al": expires_at().isoformat(timespec="seconds"),
    **{name: _read(folder / file) for name, file in FILES.items()},
  }
