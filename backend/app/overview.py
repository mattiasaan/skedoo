"""Agenda e lezioni di oggi con UNA richiesta a ClasseViva: l'endpoint "overview" (Classeviva.py `panoramica_da_a`).

Aprendo la Home il frontend chiede insieme l'agenda dei prossimi 30 giorni (lo stesso intervallo di Compiti e della
pagina della materia, UPCOMING_WINDOW_DAYS in frontend/src/lib/agenda.js) e le lezioni di oggi. L'overview dello stesso
intervallo contiene entrambe: le due chiamate usano la stessa chiave della cache per utente, che le unisce in una sola
richiesta. Le altre richieste (un mese dell'agenda, il registro di un giorno passato) restano quelle di sempre.

Spento di default (CLASSEVIVA_OVERVIEW=false): va prima verificato con un account vero che l'overview contenga
esattamente le stesse voci di agendav2 e del registro (scripts/check_overview.py). Se ClasseViva risponde in modo
inatteso, per un'ora si torna alle richieste separate.

Dell'overview si tengono solo agenda e lezioni: note disciplinari, voti ed eventi (assenze) che contiene si scartano
appena arrivano (`classeviva.keep_agenda_and_lessons`, prima della cache).
"""
import logging
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from .classeviva import ActiveSession
from .config import get_settings
from .errors import AppError

log = logging.getLogger("skedoo")

METHOD = "panoramica_da_a"
WINDOW_DAYS = 30  # = UPCOMING_WINDOW_DAYS del frontend
OFF_SECONDS = 3600  # dopo una risposta inattesa, per quanto si torna alle richieste separate
_off_until = 0.0


def today() -> date:
  return datetime.now(ZoneInfo(get_settings().timezone)).date()


def window(start: date) -> tuple[date, date] | None:
  """Da `start`, WINDOW_DAYS giorni. None se si esce dall'anno scolastico di Classeviva.py (1 settembre - 30 giugno):
  ClasseViva rifiuterebbe le date, meglio le richieste di sempre."""
  end = start + timedelta(days=WINDOW_DAYS - 1)
  year = start.year if start.month >= 9 else start.year - 1
  return (start, end) if end <= date(year + 1, 6, 30) else None


def reset() -> None:
  global _off_until
  _off_until = 0.0


def _turn_off(reason: str) -> None:
  global _off_until
  _off_until = time.monotonic() + OFF_SECONDS
  log.warning("Overview di ClasseViva non utilizzabile (%s): per un'ora agenda e lezioni con richieste separate", reason)


async def _fetch(session: ActiveSession, span: tuple[date, date]) -> dict | None:
  if not get_settings().classeviva_overview or time.monotonic() < _off_until:
    return None
  try:
    raw = await session.call(METHOD, span[0].isoformat(), span[1].isoformat())
  except AppError as e:
    if e.code not in ("classeviva_error", "invalid_parameter", "date_out_of_range"):
      raise  # ClasseViva non disponibile, coda piena, sessione: come per qualsiasi altra chiamata
    _turn_off(e.code)
    return None
  if not expected(raw):
    _turn_off("formato inatteso")
    return None
  return raw


def expected(raw) -> bool:
  """Il formato che conosciamo: liste di voci, e ogni lezione con la sua data (senza, il registro di oggi sembrerebbe
  vuoto invece di tornare alla richiesta di sempre)."""
  if not isinstance(raw, dict) or not isinstance(raw.get("agenda"), list) or not isinstance(raw.get("lessons"), list):
    return False
  return (all(isinstance(item, dict) for item in raw["agenda"])
          and all(isinstance(item, dict) and isinstance(item.get("evtDate"), str) for item in raw["lessons"]))


async def agenda(session: ActiveSession, da: date, a: date) -> list | None:
  """L'agenda dall'overview se [da, a] è proprio la finestra dei prossimi giorni, altrimenti None."""
  span = window(today())
  if span is None or (da, a) != span:
    return None
  raw = await _fetch(session, span)
  return None if raw is None else raw["agenda"]


async def lessons(session: ActiveSession, day: date) -> list | None:
  """Le lezioni di `day` dall'overview se `day` è oggi, altrimenti None."""
  if day != today() or (span := window(day)) is None:
    return None
  raw = await _fetch(session, span)
  if raw is None:
    return None
  return [item for item in raw["lessons"] if item["evtDate"] == day.isoformat()]
