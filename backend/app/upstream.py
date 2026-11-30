"""Tutte le richieste HTTP a ClasseViva passano da qui.

Partono tutte dallo stesso IP (il server), per tutti gli utenti, e ClasseViva è dietro Akamai, un servizio anti-bot:
un blocco arriva come 403 con una pagina HTML "Access Denied" (riferimento errors.edgesuite.net). Questo modulo evita di
dare motivi per bloccarci e, se succede lo stesso, smette subito di insistere:

- `GatedAdapter` va montato su ogni `requests.Session` che parla con ClasseViva (`attach`, `mount`): vede ogni singola
  richiesta, compresi i login fatti dentro Classeviva.py;
- tetto globale di richieste al secondo (token bucket) e uno più stretto per i login, i più sospetti visti da fuori
  (tanti account diversi dallo stesso IP);
- interruttore: con il blocco di Akamai, un 429 o troppi errori 5xx o di rete di fila, per un po' non parte più niente
  e i client ricevono 503 (`UpstreamUnavailable`);
- `slot()` limita le chiamate in corso insieme (l'attesa è async, non occupa thread);
- contatori senza dati personali, scritti nel log ogni 5 minuti (`log_stats`, da main.py).

Classeviva.py non mette il codice HTTP nelle sue eccezioni: `last_status()` dice qual è stato l'ultimo nel thread
corrente, così app/classeviva.py rifà il login solo per una sessione davvero scaduta.

Lo stato vive nella memoria del processo: vale per tutto il server perché l'API gira con un solo processo
(uvicorn --workers 1). Il worker della bacheca è un altro processo e ha il suo.
"""
import asyncio
import logging
import math
import threading
import time
from collections import Counter, deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter

from .config import get_settings

log = logging.getLogger("skedoo")

SESSION_EXPIRED = (401, 403)  # così ClasseViva risponde a una sessione scaduta: lì (e solo lì) si rifà il login
LOGIN_PATH = "/home/app/default/login.php"  # primo passo di ogni login di Classeviva.py (poi AuthApi4 e whoami)

BLOCK_SECONDS, BLOCK_MAX_SECONDS = 30 * 60, 2 * 3600  # pausa dopo il blocco di Akamai (raddoppia se si ripete)
THROTTLE_SECONDS = 60  # pausa dopo un 429 senza Retry-After
FAILURES, FAILURE_WINDOW = 5, 60  # tanti errori 5xx o di rete in questi secondi aprono l'interruttore...
DOWN_SECONDS, DOWN_MAX_SECONDS = 60, 10 * 60  # ...per questo tempo (raddoppia se si ripete)
BUSY_RETRY_SECONDS = 5  # Retry-After suggerito quando la coda è piena
MAX_ERROR_PAGE_BYTES = 64 * 1024  # le pagine di errore più grandi non si leggono per riconoscere il blocco


class UpstreamUnavailable(Exception):
  """ClasseViva adesso non va chiamato (blocco, 429, guasto). `retry_after`: secondi da suggerire al client."""

  def __init__(self, retry_after: float, reason: str):
    super().__init__(reason)
    self.retry_after = max(1, math.ceil(retry_after))
    self.reason = reason


class UpstreamBusy(UpstreamUnavailable):
  """Il limite è nostro: troppe richieste in questo momento."""


# ---------- interruttore ----------
class Breaker:
  """Aperto = per un po' nessuna richiesta parte. Le aperture ripetute senza risposte buone in mezzo raddoppiano."""

  def __init__(self):
    self._lock = threading.Lock()
    self._until = 0.0
    self._reason = ""
    self._failures: deque[float] = deque()
    self._strikes: Counter = Counter()  # aperture per motivo dall'ultima risposta buona

  def remaining(self) -> float:
    with self._lock:
      return max(0.0, self._until - time.monotonic())

  def is_open(self) -> bool:
    return self.remaining() > 0

  def reason(self) -> str:
    with self._lock:
      return self._reason

  def check(self) -> None:
    with self._lock:
      wait, reason = self._until - time.monotonic(), self._reason
    if wait > 0:
      raise UpstreamUnavailable(wait, reason)

  def open(self, reason: str, seconds: float, max_seconds: float | None = None) -> float:
    """Apre per `seconds` (raddoppiati a ogni ripetizione, fino a `max_seconds` se indicato). Restituisce la pausa."""
    with self._lock:
      self._strikes[reason] += 1
      if max_seconds is not None:
        seconds = min(seconds * 2 ** (self._strikes[reason] - 1), max_seconds)
      until = time.monotonic() + seconds
      if until > self._until:
        self._until, self._reason = until, reason
      self._failures.clear()
    return seconds

  def failure(self) -> float | None:
    """Errore 5xx o di rete. Restituisce la pausa se ha aperto l'interruttore, altrimenti None."""
    with self._lock:
      now = time.monotonic()
      self._failures.append(now)
      while self._failures and now - self._failures[0] >= FAILURE_WINDOW:
        self._failures.popleft()
      if len(self._failures) < FAILURES:
        return None
    return self.open("guasto", DOWN_SECONDS, DOWN_MAX_SECONDS)

  def success(self) -> bool:
    """Risposta buona: azzera errori e aperture. True se prima c'era stata una pausa (per il log)."""
    with self._lock:
      paused = bool(self._strikes)
      self._failures.clear()
      self._strikes.clear()
    return paused


# ---------- budget di richieste ----------
class TokenBucket:
  """`rate` gettoni al secondo, al massimo `burst` accumulati. Chi non trova un gettone prenota il prossimo e aspetta
  il suo turno; se il turno è oltre `max_wait` rinuncia (`UpstreamBusy`) senza prenotare. Thread-safe."""

  def __init__(self, rate: float, burst: int):
    self.rate, self.burst = rate, burst
    self._tokens = float(burst)
    self._time = time.monotonic()
    self._lock = threading.Lock()

  def take(self, max_wait: float, reason: str) -> None:
    with self._lock:
      now = time.monotonic()
      self._tokens = min(self.burst, self._tokens + (now - self._time) * self.rate)
      self._time = now
      wait = 0.0 if self._tokens >= 1 else (1 - self._tokens) / self.rate
      if wait > max_wait:
        raise UpstreamBusy(wait, reason)
      self._tokens -= 1
    if wait:
      time.sleep(wait)


# ---------- contatori ----------
class Stats:
  def __init__(self):
    self._lock = threading.Lock()
    self._counts: Counter = Counter()

  def add(self, name: str, n: int = 1) -> None:
    with self._lock:
      self._counts[name] += n

  def flush(self) -> dict[str, int]:
    """I conteggi dall'ultima chiamata, poi azzerati."""
    with self._lock:
      counts, self._counts = dict(self._counts), Counter()
    return counts


_local = threading.local()


def last_status() -> int | None:
  """Codice HTTP dell'ultima risposta di ClasseViva in questo thread (None: nessuna risposta o errore di rete)."""
  return getattr(_local, "status", None)


def clear_last_status() -> None:
  _local.status = None


def retry_after(response: requests.Response) -> float | None:
  value = response.headers.get("retry-after", "").strip()
  if value.isdigit():
    return min(float(value), BLOCK_MAX_SECONDS)
  try:
    return min(max(0.0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()), BLOCK_MAX_SECONDS)
  except (TypeError, ValueError):
    return None


def is_akamai_block(response: requests.Response) -> bool:
  """La pagina "Access Denied" di Akamai (403, HTML, con il riferimento errors.edgesuite.net). Un 403 di ClasseViva
  (sessione scaduta) è un'altra cosa: confonderli fermerebbe tutti per mezz'ora, quindi si guarda il contenuto."""
  if response.status_code != 403 or "html" not in response.headers.get("content-type", "").lower():
    return False
  declared = response.headers.get("content-length", "")
  if declared.isdigit() and int(declared) > MAX_ERROR_PAGE_BYTES:
    return False
  try:
    body = response.content[:MAX_ERROR_PAGE_BYTES]
  except (requests.RequestException, RuntimeError):
    return False
  # nella pagina vera il riferimento è scritto con entità HTML (errors&#46;edgesuite&#46;net)
  return b"edgesuite" in body or (b"Access Denied" in body and b"Reference" in body)


class Gate:
  """Lo stato condiviso da tutte le richieste del processo."""

  def __init__(self):
    self.breaker = Breaker()
    self.stats = Stats()
    self._lock = threading.Lock()
    self._requests: TokenBucket | None = None
    self._logins: TokenBucket | None = None
    self._slots: asyncio.Semaphore | None = None

  def _buckets(self) -> tuple[TokenBucket, TokenBucket]:
    with self._lock:
      if self._requests is None:
        s = get_settings()
        self._requests = TokenBucket(s.upstream_rate_per_second, s.upstream_burst)
        # fino a un terzo dei login di un minuto possono arrivare insieme (es. la campanella), poi la media
        self._logins = TokenBucket(s.upstream_logins_per_minute / 60, max(1, s.upstream_logins_per_minute // 3))
      return self._requests, self._logins

  def semaphore(self) -> asyncio.Semaphore:
    if self._slots is None:  # creato al primo uso, nel loop dell'API
      self._slots = asyncio.Semaphore(get_settings().upstream_max_concurrent)
    return self._slots

  def before(self, url: str) -> None:
    """Prima di ogni richiesta: interruttore, poi budget dei login (se è un login) e delle richieste."""
    try:
      self.breaker.check()
      requests_budget, logins_budget = self._buckets()
      max_wait = get_settings().upstream_max_wait_seconds
      if urlsplit(url).path == LOGIN_PATH:
        logins_budget.take(max_wait, "troppi login")
        self.stats.add("login")
      requests_budget.take(max_wait, "troppe richieste")
    except UpstreamUnavailable:
      self.stats.add("rifiutate")
      raise
    self.stats.add("richieste")

  def after(self, response: requests.Response) -> None:
    """Dopo ogni risposta: blocco e 429 aprono l'interruttore (e sollevano), i 5xx contano come guasto."""
    status = _local.status = response.status_code
    if status == 403 and is_akamai_block(response):
      response.close()
      seconds = self.breaker.open("blocco di Akamai", BLOCK_SECONDS, BLOCK_MAX_SECONDS)
      self.stats.add("bloccate")
      log.error("ClasseViva BLOCCATO: Akamai rifiuta le richieste del server. Pausa di %d minuti (deploy/DEBUG.md)",
                seconds // 60)
      raise UpstreamUnavailable(seconds, "blocco di Akamai")
    if status == 429:
      response.close()
      seconds = self.breaker.open("429", retry_after(response) or THROTTLE_SECONDS)
      self.stats.add("429")
      log.warning("ClasseViva ha risposto 429 (troppe richieste): pausa di %d secondi", seconds)
      raise UpstreamUnavailable(seconds, "429")
    if status >= 500:
      self.stats.add("5xx")
      self._failure()
    elif status >= 400:
      self.stats.add("4xx")
    else:
      self.stats.add("ok")
      if self.breaker.success():
        log.info("ClasseViva risponde di nuovo normalmente")

  def network_error(self) -> None:
    _local.status = None
    self.stats.add("errori_rete")
    self._failure()

  def _failure(self) -> None:
    seconds = self.breaker.failure()
    if seconds is not None:
      log.warning("ClasseViva non risponde (%d errori in %d secondi): pausa di %d secondi", FAILURES, FAILURE_WINDOW,
                  seconds)


gate = Gate()


def reset() -> None:
  """Stato da capo, con le impostazioni attuali (test)."""
  global gate
  gate = Gate()


class GatedAdapter(HTTPAdapter):
  """Adapter di requests che fa passare ogni richiesta da `gate` (budget, interruttore, contatori)."""

  def send(self, request, **kwargs):
    gate.before(request.url)
    try:
      response = super().send(request, **kwargs)
    except requests.RequestException:
      gate.network_error()
      raise
    gate.after(response)
    return response


def mount(http: requests.Session) -> requests.Session:
  adapter = GatedAdapter()
  http.mount("https://", adapter)
  http.mount("http://", adapter)
  return http


_warned = False


def attach(utente) -> None:
  """Monta il GatedAdapter sulla sessione requests di un `Utente` di Classeviva.py (attributo interno `_sessione`)."""
  global _warned
  http = getattr(utente, "_sessione", None)
  if isinstance(http, requests.Session):
    mount(http)
  elif not _warned:
    _warned = True
    log.warning("Utente senza sessione requests (_sessione): le richieste a ClasseViva non passano dai limiti globali")


@asynccontextmanager
async def slot():
  """Un posto tra le chiamate a ClasseViva in corso (`upstream_max_concurrent`). Se non si libera entro
  `upstream_max_wait_seconds`: `UpstreamBusy`."""
  semaphore = gate.semaphore()
  try:
    await asyncio.wait_for(semaphore.acquire(), get_settings().upstream_max_wait_seconds)
  except TimeoutError:
    gate.stats.add("rifiutate")
    raise UpstreamBusy(BUSY_RETRY_SECONDS, "coda piena") from None
  try:
    yield
  finally:
    semaphore.release()


def log_stats() -> None:
  """Una riga di log con i conteggi dall'ultima volta (nessun dato personale). Niente riga se non è successo niente."""
  counts = gate.stats.flush()
  paused = gate.breaker.remaining()
  if not counts and not paused:
    return
  text = " ".join(f"{name}={value}" for name, value in sorted(counts.items())) or "nessuna richiesta"
  if paused:
    text += f" | in pausa ancora {math.ceil(paused)} s ({gate.breaker.reason()})"
  log.info("ClasseViva: %s", text)
