"""Agenda, lezioni di oggi, voti e assenze recenti con UNA richiesta a ClasseViva: l'endpoint "overview" (Classeviva.py
`panoramica_da_a`).

La finestra va da PAST_DAYS giorni fa ai prossimi WINDOW_DAYS giorni (oggi compreso, sempre dentro l'anno scolastico).
Con CLASSEVIVA_OVERVIEW=true la stessa risposta, in cache per utente, serve:
- `GET /agenda` per ogni intervallo dentro la finestra: i prossimi 30 giorni della Home, di Compiti e della pagina della
  materia (UPCOMING_WINDOW_DAYS in frontend/src/lib/agenda.js) e i giorni passati, come il mese della schermata Agenda;
- `GET /lezioni` di oggi;
- `GET /assenze` per un intervallo dentro la finestra: gli ultimi 30 giorni di Profilo e Home (RECENT_DAYS nel frontend);
- `GET /grades` dell'anno in corso: la lista dei voti dell'anno resta in cache fino a 6 ore (RETENTION_SECONDS in
  classeviva.py) e l'overview dice se nella finestra c'è un voto nuovo, cambiato o sparito. Solo allora la lista si
  richiede (`grades`).
Il resto (il registro di un giorno passato, un mese fuori dalla finestra, le assenze di tutto l'anno) resta com'era.

Spento di default (CLASSEVIVA_OVERVIEW=false): va prima verificato con un account vero che l'overview contenga
esattamente le stesse voci delle richieste di sempre (scripts/check_overview.py). Se ClasseViva risponde in modo
inatteso, per un'ora si torna alle richieste separate.

Dell'overview si tiene solo quello che serve (`keep`, applicata prima della cache): note disciplinari, motivi delle
assenze, lezioni dei giorni passati e il resto della risposta si scartano appena arrivano.
"""
import logging
import time
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from . import upstream
from .classeviva import ActiveSession, store, without_absence_reasons
from .config import get_settings
from .errors import AppError

log = logging.getLogger("skedoo")

METHOD = "panoramica_da_a"
WINDOW_DAYS = 30  # da oggi in avanti, oggi compreso: = UPCOMING_WINDOW_DAYS del frontend
PAST_DAYS = 30  # all'indietro: = RECENT_DAYS del frontend (assenze), ed è quanto si vede dell'agenda passata
OFF_SECONDS = 3600  # dopo una risposta inattesa, per quanto si torna alle richieste separate
# campi dei voti confrontati tra overview e lista dell'anno: quelli che legge app/grades.py, tranne weightFactor.
# L'overview lo scrive diverso (verificato con un account vero il 29/11/2026: diverso in 22 voci) e al Galilei non conta
GRADE_FIELDS = ("evtDate", "subjectId", "subjectDesc", "subjectCode", "displayValue", "decimalValue", "componentDesc",
                "periodPos", "periodDesc", "notesForFamily", "color", "canceled", "noAverage")
_off_until = 0.0


def today() -> date:
  return datetime.now(ZoneInfo(get_settings().timezone)).date()


def window(day: date) -> tuple[date, date] | None:
  """Da PAST_DAYS giorni prima di `day` (non prima del 1° settembre) ai WINDOW_DAYS giorni da `day`. None se si esce
  dall'anno scolastico di Classeviva.py (1 settembre - 30 giugno): ClasseViva rifiuterebbe le date, meglio le
  richieste di sempre."""
  year = day.year if day.month >= 9 else day.year - 1
  start = max(day - timedelta(days=PAST_DAYS), date(year, 9, 1))
  end = day + timedelta(days=WINDOW_DAYS - 1)
  return (start, end) if end <= date(year + 1, 6, 30) else None


def args(span: tuple[date, date]) -> tuple[str, str]:
  """Gli argomenti di `panoramica_da_a` (e la chiave della cache) per una finestra."""
  return span[0].isoformat(), span[1].isoformat()


def reset() -> None:
  global _off_until
  _off_until = 0.0


def _turn_off(reason: str) -> None:
  global _off_until
  _off_until = time.monotonic() + OFF_SECONDS
  log.warning("Overview di ClasseViva non utilizzabile (%s): per un'ora richieste separate", reason)


def keep(raw):
  """Quello che resta dell'overview: agenda della finestra, lezioni di oggi, voti e assenze (senza motivi) della
  finestra. Le lezioni senza una data restano: le vede `expected`, che torna alle richieste separate."""
  if not isinstance(raw, dict):
    return raw
  lessons, day = raw.get("lessons"), today().isoformat()
  if isinstance(lessons, list):
    lessons = [item for item in lessons
               if not (isinstance(item, dict) and isinstance(item.get("evtDate"), str)) or item["evtDate"] == day]
  return {"agenda": raw.get("agenda"), "lessons": lessons, "grades": raw.get("grades"),
          "events": without_absence_reasons(raw.get("events"))}


def _records(items) -> bool:
  return isinstance(items, list) and all(isinstance(item, dict) for item in items)


def expected(raw) -> bool:
  """Il formato che conosciamo: liste di voci, e ogni lezione con la sua data (senza, il registro di oggi sembrerebbe
  vuoto invece di tornare alla richiesta di sempre). Voti ed eventi si controllano dove servono."""
  if not isinstance(raw, dict) or not _records(raw.get("agenda")) or not _records(raw.get("lessons")):
    return False
  return all(isinstance(item.get("evtDate"), str) for item in raw["lessons"])


async def _fetch(session: ActiveSession, span: tuple[date, date]) -> dict | None:
  if not get_settings().classeviva_overview or time.monotonic() < _off_until:
    return None
  try:
    raw = await session.call(METHOD, *args(span))
  except AppError as e:
    if e.code not in ("classeviva_error", "invalid_parameter", "date_out_of_range"):
      raise  # ClasseViva non disponibile, coda piena, sessione: come per qualsiasi altra chiamata
    _turn_off(e.code)
    return None
  if not expected(raw):
    _turn_off("formato inatteso")
    return None
  return raw


def _span_for(da: date, a: date) -> tuple[date, date] | None:
  """La finestra di oggi, se [da, a] ci sta dentro."""
  span = window(today())
  return span if span is not None and span[0] <= da <= a <= span[1] else None


def agenda_between(items: list, da: date, a: date) -> list:
  """Le voci dell'agenda che toccano [da, a] (come agendav2 per un intervallo)."""
  first, last = da.isoformat(), a.isoformat()

  def overlaps(item: dict) -> bool:
    begin = str(item.get("evtDatetimeBegin") or "")[:10]
    end = str(item.get("evtDatetimeEnd") or "")[:10] or begin
    return begin <= last and end >= first
  return [item for item in items if isinstance(item, dict) and overlaps(item)]


def dated_between(items: list, da: date, a: date) -> list:
  """Le voci (lezioni, voti, assenze) con evtDate in [da, a]."""
  first, last = da.isoformat(), a.isoformat()
  return [item for item in items if isinstance(item, dict) and first <= str(item.get("evtDate") or "") <= last]


async def agenda(session: ActiveSession, da: date, a: date) -> list | None:
  """Le voci dell'agenda di [da, a] dall'overview, se l'intervallo sta nella finestra; altrimenti None."""
  if (span := _span_for(da, a)) is None or (raw := await _fetch(session, span)) is None:
    return None
  return agenda_between(raw["agenda"], da, a)


async def lessons(session: ActiveSession, day: date) -> list | None:
  """Le lezioni di `day` dall'overview se `day` è oggi, altrimenti None."""
  if day != today() or (span := window(day)) is None or (raw := await _fetch(session, span)) is None:
    return None
  return dated_between(raw["lessons"], day, day)


async def absences(session: ActiveSession, da: date, a: date) -> list | None:
  """Assenze, ritardi e uscite di [da, a] dall'overview, se l'intervallo sta nella finestra; altrimenti None."""
  if (span := _span_for(da, a)) is None or (raw := await _fetch(session, span)) is None:
    return None
  return dated_between(raw["events"], da, a) if _records(raw.get("events")) else None


def same_grades(listed, from_overview: list, span: tuple[date, date]) -> bool:
  """Nella finestra la lista dei voti dell'anno e l'overview hanno gli stessi voti (stessi id, stessi GRADE_FIELDS)?"""
  if not isinstance(listed, list):
    return False
  mine = {g.get("evtId"): g for g in dated_between(listed, *span)}
  theirs = {g.get("evtId"): g for g in from_overview}
  return mine.keys() == theirs.keys() and all(mine[i].get(f) == theirs[i].get(f) for i in mine for f in GRADE_FIELDS)


async def grades(session: ActiveSession, anno: str) -> list | None:
  """I voti dell'anno in corso (`anno`) senza chiederli a ClasseViva, se l'overview dice che nella finestra non è
  cambiato niente; richiesti di nuovo se è cambiato qualcosa. None: richiesta di sempre (la prima volta, dopo le 6 ore
  di conservazione, con l'overview spento o inutilizzabile)."""
  listed = store.cache.peek(session.username, "voti", (anno,))
  if listed is None or (span := window(today())) is None:
    return None  # la lista dell'anno si chiede comunque: niente overview in più solo per confrontarla
  raw = await _fetch(session, span)
  if raw is None or not _records(raw.get("grades")):
    return None
  listed_at, value = listed
  seen = store.cache.peek(session.username, METHOD, args(span))
  if seen is not None and listed_at > seen[0]:
    return value  # la lista è arrivata dopo l'overview: sa già tutto quello che sa lui
  if same_grades(value, raw["grades"], span):
    upstream.gate.stats.add("voti_invariati")
    return value
  upstream.gate.stats.add("voti_cambiati")
  return await session.call("voti", anno, refresh=True)
