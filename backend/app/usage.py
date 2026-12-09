"""Quante persone usano Skedoo: utenti nuovi, ricorrenti e collegati adesso. Li legge la dashboard del titolare
(deploy/stats/dashboard.py) da GET /internal/stats.

- Ogni richiesta con il token (e ogni login) segna l'utente come visto, in memoria; ogni minuto i visti vanno nel
  database: per ogni utente un HMAC dello username con JWT_SECRET, il giorno del primo e dell'ultimo utilizzo; per
  ogni giorno quanti nuovi e quanti ricorrenti. Niente ore, IP, dispositivi o pagine aperte.
- Nuovo = primo utilizzo in assoluto (o il primo dopo `usage_retention_days` di inattività, quando lo pseudonimo è
  già stato cancellato). Ricorrente = ha usato l'app oggi ed era già stato visto in un giorno precedente.
- Collegati = utenti distinti con una richiesta negli ultimi minuti, dalle sessioni in memoria.
- Tutto spento finché mancano STATS_TOKEN o DATABASE_URL. Se cambia JWT_SECRET gli pseudonimi cambiano e tutti
  risultano nuovi una volta.
"""
import hashlib
import hmac
import logging
import threading
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from . import db as appdb
from .classeviva import store
from .config import get_settings
from .errors import AppError

log = logging.getLogger("skedoo")
router = APIRouter(prefix="/internal", include_in_schema=False)

FLUSH_SECONDS = 60  # ogni quanto i visti passano dalla memoria al database (main.py)
HISTORY_DAYS = 30  # giorni nel grafico della dashboard
ONLINE_WINDOWS = {"5m": 5 * 60, "15m": 15 * 60, "60m": 60 * 60}
# header che Caddy e cloudflared aggiungono: con uno di questi la richiesta arriva da internet, non dal Pi
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "cf-ray")


def user_hash(username: str) -> str:
  """HMAC con un prefisso suo: non coincide con `pseudonym()` dei log, quindi le due cose non si collegano."""
  key = get_settings().jwt_secret.encode()
  return hmac.new(key, b"usage:" + username.strip().lower().encode(), hashlib.sha256).hexdigest()


def today() -> date:
  return datetime.now(ZoneInfo(get_settings().timezone)).date()


class Tracker:
  def __init__(self):
    self._seen: set[str] = set()
    self._lock = threading.Lock()
    self._flush_lock = threading.Lock()  # il giro periodico e /internal/stats non scrivono insieme
    self._pruned_on: date | None = None

  def seen(self, username: str) -> None:
    if get_settings().usage_enabled:
      with self._lock:
        self._seen.add(username.strip().lower())

  def clear(self) -> None:
    with self._lock:
      self._seen.clear()
    self._pruned_on = None

  def flush(self, day: date | None = None) -> None:
    """Scrive nel database chi è stato visto dall'ultimo giro. Se il database non risponde i visti tornano in coda."""
    if not get_settings().usage_enabled:
      return
    day = day or today()
    with self._flush_lock:
      with self._lock:
        users, self._seen = self._seen, set()
      try:
        with Session(appdb.get_engine()) as db, db.begin():
          if users:
            self._record(db, {user_hash(u) for u in users}, day)
          if self._pruned_on != day:
            self._prune(db, day)
      except Exception:
        with self._lock:
          self._seen |= users
        raise
      if self._pruned_on != day:
        self._pruned_on = day

  @staticmethod
  def _record(db: Session, hashes: set[str], day: date) -> None:
    rows = {r.user_hash: r for r in db.scalars(select(appdb.UsageUser).where(appdb.UsageUser.user_hash.in_(hashes)))}
    new = returning = 0
    for h in hashes:
      row = rows.get(h)
      if row is None:
        db.add(appdb.UsageUser(user_hash=h, first_seen=day, last_seen=day))
        new += 1
      elif row.last_seen < day:  # primo utilizzo di oggi di un utente già visto
        row.last_seen = day
        returning += 1
    if new or returning:
      totals = db.get(appdb.UsageDay, day) or appdb.UsageDay(day=day, new_users=0, returning_users=0)
      totals.new_users += new
      totals.returning_users += returning
      db.add(totals)

  @staticmethod
  def _prune(db: Session, day: date) -> None:
    cutoff = day - timedelta(days=get_settings().usage_retention_days)
    gone = db.execute(delete(appdb.UsageUser).where(appdb.UsageUser.last_seen < cutoff)).rowcount
    if gone:
      log.info("Statistiche d'uso: cancellati %d pseudonimi inattivi da più di %d giorni", gone,
               get_settings().usage_retention_days)


tracker = Tracker()


# ---------- GET /internal/stats ----------
class DayOut(BaseModel):
  data: date
  nuovi: int
  ricorrenti: int


class StatsOut(BaseModel):
  generato: datetime
  online: dict[str, int]  # utenti distinti con una richiesta negli ultimi 5, 15, 60 minuti
  sessioni_aperte: int  # sessioni in memoria (scadono dopo JWT_TTL_HOURS di inattività)
  utenti_con_sessione: int
  oggi: DayOut
  attivi_7g: int  # utenti distinti con almeno un utilizzo negli ultimi 7 giorni (oggi compreso)
  attivi_30g: int
  utenti_totali: int  # pseudonimi nel database (visti negli ultimi `usage_retention_days`)
  dal: date | None  # primo giorno con dati
  giorni: list[DayOut]  # ultimi HISTORY_DAYS giorni, dal più vecchio, anche quelli a zero


def _allowed(request: Request) -> bool:
  token = get_settings().stats_token
  if not token or not get_settings().database_url:
    return False
  if any(h in request.headers for h in PROXY_HEADERS):  # solo dal Pi (127.0.0.1:API_PORT), mai via Caddy o tunnel
    return False
  sent = request.headers.get("authorization", "")
  return hmac.compare_digest(sent.encode(), f"Bearer {token}".encode())


@router.get("/stats", response_model=StatsOut)
def stats(request: Request):
  """Per la dashboard del titolare. Senza token giusto, o se passa da un proxy, risponde 404 come un percorso che non
  esiste: da internet non si capisce nemmeno che c'è."""
  if not _allowed(request):
    raise AppError(404, "not_found", "Not Found")
  day = today()
  tracker.flush(day)  # i numeri comprendono anche l'ultimo minuto
  first = day - timedelta(days=HISTORY_DAYS - 1)
  U, D = appdb.UsageUser, appdb.UsageDay
  with Session(appdb.get_engine()) as db:
    totals = {r.day: r for r in db.scalars(select(D).where(D.day >= first))}
    active = lambda days: db.scalar(select(func.count()).select_from(U).where(U.last_seen > day - timedelta(days=days)))
    attivi_7g, attivi_30g = active(7), active(30)
    utenti_totali = db.scalar(select(func.count()).select_from(U))
    dal = db.scalar(select(func.min(D.day)))
  giorni = []
  for i in range(HISTORY_DAYS):
    d = first + timedelta(days=i)
    t = totals.get(d)
    giorni.append(DayOut(data=d, nuovi=t.new_users if t else 0, ricorrenti=t.returning_users if t else 0))
  sessions = store.activity(ONLINE_WINDOWS.values())
  return StatsOut(
    generato=datetime.now(ZoneInfo(get_settings().timezone)),
    online=dict(zip(ONLINE_WINDOWS, sessions["users_within"])),
    sessioni_aperte=sessions["sessions"], utenti_con_sessione=sessions["users"],
    oggi=giorni[-1], attivi_7g=attivi_7g, attivi_30g=attivi_30g, utenti_totali=utenti_totali, dal=dal, giorni=giorni,
  )
