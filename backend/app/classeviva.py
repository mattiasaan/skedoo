"""Sessioni ClasseViva.

Classeviva.py ha metodi `async` ma usa `requests` (sincrono): chiamati direttamente bloccherebbero FastAPI.
Qui ogni chiamata gira in un thread, con un lock per sessione; le risposte stanno in una cache per utente
(`ResponseCache`) e ogni richiesta HTTP passa dai limiti globali di app/upstream.py.

La sessione ClasseViva di un utente si riusa oltre i 90 minuti dopo cui Classeviva.py rifarebbe il login, fino a
CLASSEVIVA_SESSION_MAX_MINUTES: un login sono 3 richieste e circa un secondo di attesa (vedi `CvSession._prepare`).

Ogni login crea una sessione con un `sid` (scritto nel JWT). Le sessioni stanno solo in memoria e se il server
si riavvia spariscono: il frontend riceve 401 `session_expired` e rifà il login.

La password serve a ricollegarsi a ClasseViva quando la sua sessione scade (circa ogni ora e mezza). Il server
la tiene SOLO cifrata (AES-256-GCM): la chiave è casuale per ogni sessione e sta solo nel JWT dell'utente, non sul
server. Chi copia la memoria del server trova solo password cifrate; ognuna viene decifrata per la durata di una
singola chiamata a ClasseViva di quell'utente e poi tolta dall'oggetto `Utente`.
"""
import asyncio
import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import NamedTuple
from zoneinfo import ZoneInfo

import requests
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from classeviva import Utente, eccezioni

from . import upstream
from .config import get_settings
from .errors import AppError

log = logging.getLogger("skedoo")


def translate(exc: Exception) -> AppError:
  """Da eccezione di Classeviva.py (o di app/upstream.py) a errore per il frontend."""
  if isinstance(exc, upstream.UpstreamBusy):
    return AppError(503, "busy", "Skedoo è molto usato in questo momento, riprova tra qualche secondo",
                    {"Retry-After": str(exc.retry_after)})
  if isinstance(exc, upstream.UpstreamUnavailable):
    return AppError(503, "classeviva_unavailable", "ClasseViva non risponde in questo momento, riprova tra qualche minuto",
                    {"Retry-After": str(exc.retry_after)})
  if isinstance(exc, eccezioni.PasswordNonValida):
    return AppError(401, "invalid_credentials", "Username o password ClasseViva non validi")
  if isinstance(exc, (eccezioni.FormatoNonValido, eccezioni.ParametroNonValido)):
    return AppError(422, "invalid_parameter", "Parametro non valido (formato data: YYYY-MM-DD)")
  if isinstance(exc, eccezioni.DataFuoriGamma):
    return AppError(422, "date_out_of_range", "Data fuori dall'anno scolastico corrente")
  log.error("Errore ClasseViva: %s", exc.__class__.__name__)
  return AppError(502, "classeviva_error", "ClasseViva non ha risposto correttamente, riprova tra poco")


def pseudonym(username: str) -> str:
  """Per i log al posto dello username: lo stesso utente ha sempre lo stesso codice (si seguono i tentativi), ma il
  codice personale non compare. HMAC con JWT_SECRET: senza il segreto non si risale allo username provando tutti i
  codici possibili (S + 7 cifre + lettera sono pochi); il titolare lo ricalcola per cercare un utente nei log."""
  digest = hmac.new(get_settings().jwt_secret.encode(), username.lower().encode(), hashlib.sha256)
  return digest.hexdigest()[:12]


# ---------- dati che Skedoo non tratta ----------
ABSENCE_REASON_KEYS = ("justifReasonCode", "justifReasonDesc")


def without_absence_reasons(raw):
  """Il motivo di una giustificazione ("motivi di salute"...) è un dato relativo alla salute (art. 9 GDPR). Skedoo non
  lo mostra: sparisce dalla risposta di ClasseViva prima della cache, così non resta neanche in memoria."""
  def clean(event):
    return {k: v for k, v in event.items() if k not in ABSENCE_REASON_KEYS} if isinstance(event, dict) else event
  if isinstance(raw, dict) and isinstance(raw.get("events"), list):
    return {**raw, "events": [clean(event) for event in raw["events"]]}
  if isinstance(raw, list):
    return [clean(event) for event in raw]
  return raw


def keep_overview(raw):
  """Dell'overview si tiene solo quello che serve (`overview.keep`): note disciplinari, motivi delle assenze e lezioni
  dei giorni passati non devono restare nemmeno in memoria."""
  from .overview import keep  # app/overview.py importa questo modulo: qui, per non girare in tondo
  return keep(raw)


# metodo di Utente -> pulizia della risposta, applicata appena arriva da ClasseViva
CLEAN = {"assenze": without_absence_reasons, "assenze_da_a": without_absence_reasons,
         "panoramica_da_a": keep_overview}


# ---------- cache delle risposte ----------
# Per quanti secondi una risposta è "fresca": intanto si riusa senza chiedere niente a ClasseViva. I metodi non
# elencati usano CACHE_TTL_SECONDS. Ogni risposta resta in memoria al massimo `retention_seconds` (30 minuti; i voti 6
# ore, le materie 12: è quanto promette l'informativa); passato il fresco si usa solo se ClasseViva non risponde, e per i
# voti finché l'overview dice che non sono cambiati (app/overview.py `grades`).
FRESH_SECONDS = {
  "voti": 5 * 60,
  # quello che la Home del Galilei chiede a ogni apertura: 15 minuti coprono chi la riapre tra un'ora e l'altra
  "agenda_da_a": 15 * 60,
  "bacheca": 15 * 60,
  "lezioni_giorno": 15 * 60,  # oggi il registro si riempie durante le lezioni; i giorni passati: PAST_LESSONS_SECONDS
  "panoramica_da_a": 15 * 60,  # agenda, lezioni di oggi, voti e assenze recenti insieme (app/overview.py)
  "assenze": 10 * 60,
  "assenze_da_a": 10 * 60,
  "didattica": 30 * 60,
  "bacheca_leggi": 30 * 60,  # il testo di una comunicazione non cambia
  "carta": 30 * 60,
  "materie": 12 * 3600,  # materie con i docenti: cambiano di rado, e /grades le chiede ogni volta
}
PAST_LESSONS_SECONDS = 30 * 60
# conservazione diversa dai CACHE_STALE_SECONDS di tutti gli altri: i voti dell'anno restano finché l'overview dice che
# non sono cambiati, ma dopo 6 ore si richiedono comunque interi (un voto inserito con una data più vecchia della
# finestra dell'overview, una correzione a un voto vecchio)
RETENTION_SECONDS = {"voti": 6 * 3600}
# errori per cui si restituisce la copia vecchia (ClasseViva non risponde, troppe richieste dell'utente); mai per
# parametri sbagliati o password
STALE_OK = {"classeviva_error", "classeviva_unavailable", "busy", "rate_limited"}


def fresh_seconds(method: str, args: tuple) -> float:
  if method == "lezioni_giorno" and args:
    today = datetime.now(ZoneInfo(get_settings().timezone)).date().isoformat()
    if str(args[0]) < today:
      return PAST_LESSONS_SECONDS
  return FRESH_SECONDS.get(method, get_settings().cache_ttl_seconds)


def retention_seconds(method: str, args: tuple) -> float:
  return max(fresh_seconds(method, args), RETENTION_SECONDS.get(method, get_settings().cache_stale_seconds))


class ResponseCache:
  """Risposte di ClasseViva per UTENTE, non per dispositivo: i dispositivi dello stesso account le condividono, e una
  risposta già in cache non fa nemmeno partire il login a ClasseViva del secondo dispositivo. Due richieste uguali
  nello stesso momento ne fanno partire una sola. Solo in memoria, nel processo dell'API."""

  def __init__(self):
    self._entries: dict[tuple, tuple[float, object]] = {}  # (utente, metodo, argomenti) -> (istante, risposta)
    self._locks: dict[tuple, asyncio.Lock] = {}
    self._mutex = threading.Lock()  # il logout arriva anche dai thread degli endpoint sincroni

  def _entry(self, key: tuple, max_age: float) -> tuple[float, object] | None:
    with self._mutex:
      hit = self._entries.get(key)
    return hit if hit is not None and time.monotonic() - hit[0] < max_age else None

  def peek(self, user: str, method: str, args: tuple) -> tuple[float, object] | None:
    """La copia in cache, fresca o no, finché è conservata: (istante in cui è arrivata, risposta). Non chiede niente."""
    return self._entry((user.lower(), method, args), retention_seconds(method, args))

  async def get(self, user: str, method: str, args: tuple, fetch, refresh: bool = False):
    """La risposta di `method(*args)` per `user`: dalla cache se è fresca, altrimenti `await fetch()`.
    `refresh`: la copia in cache è superata anche se fresca, si chiede a ClasseViva (salvo una risposta arrivata nel
    frattempo da una richiesta uguale)."""
    key = (user.lower(), method, args)
    stats = upstream.gate.stats
    asked = time.monotonic()
    if not refresh and (hit := self._entry(key, fresh_seconds(method, args))) is not None:
      stats.add("cache_usata")
      return hit[1]
    lock = self._locks.setdefault(key, asyncio.Lock())
    async with lock:  # chi arriva mentre la stessa richiesta è in corso aspetta e usa la sua risposta
      hit = self._entry(key, fresh_seconds(method, args))
      if hit is not None and (not refresh or hit[0] > asked):
        stats.add("cache_usata")
        return hit[1]
      old = self._entry(key, retention_seconds(method, args))
      if old is not None and upstream.gate.breaker.is_open():  # ClasseViva in pausa: non serve nemmeno provare
        stats.add("cache_vecchia")
        return old[1]
      try:
        value = await fetch()
      except AppError as e:
        if old is not None and e.code in STALE_OK:
          stats.add("cache_vecchia")
          return old[1]
        raise
      stats.add("cache_mancante")
      with self._mutex:
        self._entries[key] = (time.monotonic(), value)
      return value

  def prune(self, users: set[str]) -> None:
    """Toglie le risposte oltre la conservazione e quelle di chi non ha più sessioni (`users`, in minuscolo)."""
    now = time.monotonic()
    with self._mutex:
      self._entries = {k: v for k, v in self._entries.items()
                       if k[0] in users and now - v[0] < retention_seconds(k[1], k[2])}
    self._locks = {k: lock for k, lock in self._locks.items() if lock.locked()}

  def drop_user(self, user: str) -> None:
    user = user.lower()
    with self._mutex:
      self._entries = {k: v for k, v in self._entries.items() if k[0] != user}

  def clear(self) -> None:
    with self._mutex:
      self._entries.clear()
    self._locks.clear()


_ACCOUNT_TYPES = {"S": "studente", "G": "genitore"}


def account_type(ident: str | None) -> str | None:
  """Studente o genitore dal codice ClasseViva (S1234567X, G1234567X). Chi accede con l'email ha l'ident
  da `whoami`; se il codice non ha la forma attesa il tipo resta sconosciuto (None)."""
  match = re.match(r"^([SG])\d", (ident or "").strip().upper())
  return _ACCOUNT_TYPES[match.group(1)] if match else None


SESSION_EXPIRED = upstream.SESSION_EXPIRED  # anche per i download (downloads.py)
LIBRARY_SESSION_SECONDS = 5400  # TEMPO_CONNESSIONE di Classeviva.py: oltre, la libreria rifarebbe il login da sola


def utcnow() -> datetime:
  return datetime.now(timezone.utc)


class Connection(NamedTuple):
  """Quanto serve per chiamare ClasseViva senza passare da Classeviva.py (vedi `CvSession.connection`)."""
  student_id: str
  headers: dict
  cookies: object  # RequestsCookieJar, copiato: chi lo usa non tocca la sessione condivisa


class CvSession:
  def __init__(self, username: str, utente: Utente):
    self.sid = secrets.token_urlsafe(18)
    self.username = username
    self.utente = utente
    self.last_used = time.monotonic()
    self.cv_login_at = time.monotonic()  # ultimo login a ClasseViva (la sessione nasce subito dopo il primo)
    self._lock = threading.Lock()
    self._turn_lock: asyncio.Lock | None = None
    self._turn_loop = None
    self._school: dict | None = None
    self._card_profile: dict = {}
    self._sealed: bytes | None = None  # nonce + password cifrata

  # ---------- password cifrata ----------
  def _aad(self) -> bytes:
    # lega il testo cifrato a questa sessione: non si può spostare su un'altra
    return f"{self.sid}|{self.username}".encode()

  def seal(self, password: str) -> bytes:
    """Cifra la password, la toglie da `Utente` e restituisce la chiave (da mettere nel JWT, non da tenere)."""
    key = AESGCM.generate_key(bit_length=256)
    nonce = secrets.token_bytes(12)
    self._sealed = nonce + AESGCM(key).encrypt(nonce, password.encode(), self._aad())
    self.utente.password = ""
    return key

  def _unseal(self, key: bytes) -> str:
    try:
      return AESGCM(key).decrypt(self._sealed[:12], self._sealed[12:], self._aad()).decode()
    except (InvalidTag, ValueError):
      raise AppError(401, "session_expired", "Sessione scaduta, effettua di nuovo il login")

  @contextmanager
  def _unlocked(self, key: bytes | None):
    """Lock della sessione e password in chiaro su `Utente` solo per la durata del blocco
    (serve se ClasseViva chiede un nuovo login). La sessione requests non è fatta per l'uso concorrente."""
    with self._lock:
      if self._sealed is not None:
        if key is None:
          raise AppError(401, "session_expired", "Sessione scaduta, effettua di nuovo il login")
        self.utente.password = self._unseal(key)
      try:
        yield
      finally:
        if self._sealed is not None:
          self.utente.password = ""

  # ---------- durata della sessione ClasseViva ----------
  def _age(self) -> float:
    return time.monotonic() - self.cv_login_at

  def _prepare(self) -> bool:
    """Prima di una chiamata (dentro il lock): login nuovo o sessione che c'è? True = sessione tenuta oltre i 90 minuti
    della libreria ("lunga"): se la chiamata va storta in un modo strano, `_looks_expired` pensa a una sessione chiusa.

    Classeviva.py decide da `utente.inizio` (istante del login, `connesso` = meno di 90 minuti fa). Fino a 90 minuti
    decide lei; dopo, entro CLASSEVIVA_SESSION_MAX_MINUTES, `inizio` si sposta ad adesso perché non rifaccia il login;
    oltre, `inizio = None` e il login si rifà come prima."""
    if getattr(self.utente, "inizio", None) is None or self._age() < LIBRARY_SESSION_SECONDS:
      return False
    if self._age() >= get_settings().classeviva_session_max_minutes * 60:
      self.utente.inizio = None
      return False
    self.utente.inizio = utcnow()
    return True

  def _call(self, method: str, args: tuple):
    upstream.clear_last_status()
    before = getattr(self.utente, "inizio", None)
    try:
      return asyncio.run(getattr(self.utente, method)(*args))
    finally:
      after = getattr(self.utente, "inizio", None)
      if after is not None and after is not before:
        self.cv_login_at = time.monotonic()  # Classeviva.py ha appena fatto il login (ha riscritto `inizio`)

  @staticmethod
  def _looks_expired(exc: Exception, long_session: bool) -> bool:
    """La chiamata è fallita perché ClasseViva ha chiuso la sessione? Allora nuovo login e un solo altro tentativo.
    Mai per blocchi, 429, 5xx o errori di rete: lì un altro giro (con login) moltiplicherebbe le richieste proprio
    quando ClasseViva è in difficoltà."""
    if isinstance(exc, upstream.UpstreamUnavailable):
      return False
    status = upstream.last_status()
    if isinstance(exc, eccezioni.ErroreHTTP) and status in SESSION_EXPIRED:
      return True  # ClasseViva lo dice chiaramente
    if not long_session or (status is not None and status >= 500):
      return False
    if isinstance(exc, (eccezioni.ErroreHTTP404, eccezioni.PasswordNonValida)):
      return False
    # sessione lunga: non sappiamo come risponde ClasseViva quando la chiude (pagina di login, JSON diverso...), quindi
    # una risposta che Classeviva.py non riesce a leggere vale come sessione chiusa. JSONDecodeError è un ValueError.
    if isinstance(exc, (ValueError, KeyError, TypeError)):
      return True
    return isinstance(exc, eccezioni.ErroreHTTP) and not isinstance(exc, requests.RequestException)

  def _note_expired(self, long_session: bool) -> None:
    """Quanto è durata davvero: serve a tarare CLASSEVIVA_SESSION_MAX_MINUTES (nessun dato personale)."""
    upstream.gate.stats.add("sessioni_scadute")
    log.info("Sessione ClasseViva chiusa da ClasseViva dopo %d minuti dal login%s", self._age() // 60,
             " (tenuta oltre i 90 della libreria)" if long_session else "")

  def _run(self, method: str, args: tuple, key: bytes | None):
    with self._unlocked(key):
      long_session = self._prepare()
      try:
        result = self._call(method, args)
      except Exception as e:
        if not self._looks_expired(e, long_session):
          raise
        self._note_expired(long_session)
        self.utente.inizio = None
        return self._call(method, args)
      if long_session:
        upstream.gate.stats.add("sessioni_lunghe_ok")  # un login risparmiato (o più d'uno)
      return result

  def _connect(self, key: bytes | None, relogin: bool) -> Connection:
    with self._unlocked(key):
      # i download non usano le sessioni lunghe: se ClasseViva le ha chiuse e risponde con una pagina HTML, quella
      # pagina non si distingue da un file da scaricare. Oltre i 90 minuti si rifà il login, come la libreria.
      if relogin or self._age() >= LIBRARY_SESSION_SECONDS:
        self.utente.inizio = None
      before = self.utente.inizio
      if not self.utente.connesso:
        asyncio.run(self.utente.accedi())
      if self.utente.inizio is not None and self.utente.inizio is not before:
        self.cv_login_at = time.monotonic()
      http = self.utente._sessione
      return Connection(str(self.utente._id), dict(http.headers), http.cookies.copy())

  def _turn(self) -> asyncio.Lock:
    """Il turno della sessione: le sue chiamate a ClasseViva vanno una alla volta (vedi `_unlocked`). Si aspetta QUI,
    prima di `upstream.slot()`: all'apertura dell'app un utente ne chiede diverse insieme, e chi aspetta il proprio
    turno non deve tenere uno dei posti di tutto il server né un thread. Un lock per event loop (i test ne usano tanti)."""
    loop = asyncio.get_running_loop()
    if self._turn_loop is not loop:
      self._turn_lock, self._turn_loop = asyncio.Lock(), loop
    return self._turn_lock

  async def call(self, method: str, *args, key: bytes | None = None, refresh: bool = False):
    """Chiama un metodo di Utente (es. call("voti", "26")) passando dalla cache dell'utente (`store.cache`).
    `refresh`: si chiede a ClasseViva anche se la copia in cache è fresca (vedi `ResponseCache.get`)."""
    self.last_used = time.monotonic()
    return await store.cache.get(self.username, method, args, lambda: self._fetch(method, args, key), refresh)

  async def _fetch(self, method: str, args: tuple, key: bytes | None):
    # limite per utente sulle chiamate vere a ClasseViva (RATE_LIMIT_UPSTREAM): le risposte dalla cache non contano.
    # Superato: la copia vecchia se c'è (STALE_OK), altrimenti 429. Import qui: app/security.py importa questo modulo
    from .security import rate_limit
    rate_limit(f"upstream:{self.username.lower()}", get_settings().rate_limit_upstream)
    try:
      async with self._turn(), upstream.slot():
        result = await asyncio.to_thread(self._run, method, args, key)
    except AppError:
      raise
    except Exception as e:
      raise self._error(e) from e
    return CLEAN[method](result) if method in CLEAN else result  # pulita prima di entrare in cache

  async def connection(self, *, key: bytes | None = None, relogin: bool = False) -> Connection:
    """Login su ClasseViva se serve, poi id studente, header e cookie per una richiesta fatta da noi.
    Serve ai download: Classeviva.py legge ogni file intero in memoria, e tenere il lock per tutto il
    trasferimento bloccherebbe le altre chiamate dell'utente. `relogin` forza un nuovo login."""
    self.last_used = time.monotonic()
    try:
      async with self._turn(), upstream.slot():
        return await asyncio.to_thread(self._connect, key, relogin)
    except AppError:
      raise
    except Exception as e:
      raise self._error(e) from e

  def _error(self, exc: Exception) -> AppError:
    """Come `translate`, ma qui la password era giusta al login: se ClasseViva ora la rifiuta (cambiata o
    reimpostata) la sessione non può più ricollegarsi. Si chiude, e il frontend riporta al login."""
    if isinstance(exc, eccezioni.PasswordNonValida):
      store.logout(self.sid)
      log.info("password ClasseViva cambiata, sessione chiusa user=%s", pseudonym(self.username))
      return AppError(401, "credentials_changed", "La password di ClasseViva è cambiata: accedi di nuovo.")
    return translate(exc)

  @property
  def profile(self) -> dict:
    d = getattr(self.utente, "dati", None)
    if not isinstance(d, dict):
      d = getattr(self.utente, "_dati", None) or {}
    return {
      "id": self.username,
      "nome": d.get("firstName") or self._card_profile.get("firstName", ""),
      "cognome": d.get("lastName") or self._card_profile.get("lastName", ""),
      "tipo": account_type(d.get("ident") or self.username),
      "scuola": self._school,
    }

  async def load_school(self, key: bytes | None = None) -> None:
    """Carica la scuola dalla carta ClasseViva, senza inserirla nel JWT."""
    if self._school is not None or not hasattr(self.utente, "carta"):
      return
    try:
      raw = await self.call("carta", key=key)
    except (AppError, eccezioni.ErroreHTTP, eccezioni.SenzaDati) as exc:
      log.warning("Scuola ClasseViva non disponibile: %s", exc.__class__.__name__)
      return
    card = raw.get("card", raw) if isinstance(raw, dict) else {}
    if not isinstance(card, dict):
      return
    self._card_profile = {
      "firstName": card.get("firstName") or "",
      "lastName": card.get("lastName") or "",
    }
    self._school = {
      "codice": card.get("schCode") or card.get("miurSchoolCode"),
      "nome": card.get("schName"),
      "dedica": card.get("schDedication"),
      "citta": card.get("schCity"),
      "provincia": card.get("schProv"),
    }


class ActiveSession:
  """La sessione vista da UNA richiesta: unisce la sessione sul server alla chiave arrivata col JWT.
  Vive solo per la durata della richiesta, così la chiave non resta in memoria sul server."""

  def __init__(self, session: CvSession, key: bytes, auth_time: int):
    self._session, self._key, self.auth_time = session, key, auth_time

  @property
  def key(self) -> bytes:
    return self._key

  def __getattr__(self, name):
    return getattr(self._session, name)

  async def call(self, method: str, *args, refresh: bool = False):
    return await self._session.call(method, *args, key=self._key, refresh=refresh)

  async def connection(self, *, relogin: bool = False) -> Connection:
    return await self._session.connection(key=self._key, relogin=relogin)


MAX_SESSIONS_PER_USER = 10  # dispositivi collegati insieme: oltre, il nuovo login chiude quello usato meno di recente


class SessionStore:
  def __init__(self):
    self._sessions: dict[str, CvSession] = {}
    self._lock = threading.Lock()
    self.cache = ResponseCache()

  async def login(self, username: str, password: str) -> tuple[CvSession, bytes]:
    """Restituisce la sessione e la chiave della password cifrata: la chiave va nel JWT e NON va conservata."""
    utente = Utente(username, password)
    upstream.attach(utente)  # da qui ogni richiesta di questo utente passa dai limiti globali
    try:
      async with upstream.slot():
        await asyncio.to_thread(lambda: asyncio.run(utente.accedi()))
    except Exception as e:
      raise translate(e) from e
    session = CvSession(username, utente)
    key = session.seal(password)
    await session.load_school(key)
    with self._lock:
      # ogni sessione tiene in memoria un client ClasseViva: login ripetuti non devono poterle accumulare senza fine
      same_user = sorted((s for s in self._sessions.values() if s.username.lower() == username.lower()),
                         key=lambda s: s.last_used)
      for old in same_user[:max(0, len(same_user) - MAX_SESSIONS_PER_USER + 1)]:
        del self._sessions[old.sid]
      self._sessions[session.sid] = session
    self.prune()  # dopo l'aggiunta, così resta in cache quanto appena letto per questo utente (la carta)
    return session, key

  def get(self, sid: str, username: str) -> CvSession:
    with self._lock:
      s = self._sessions.get(sid)
    if s is None or s.username != username:
      raise AppError(401, "session_expired", "Sessione scaduta, effettua di nuovo il login")
    s.last_used = time.monotonic()  # anche le richieste che non chiamano ClasseViva (orari, /auth/me) la tengono viva
    return s

  def prune(self) -> None:
    """Mantiene vere le durate dell'informativa: le sessioni inattive da più di JWT_TTL_HOURS spariscono dalla memoria
    (con la loro password cifrata) e le risposte di ClasseViva non restano oltre la loro conservazione
    (`retention_seconds`), né dopo l'ultima sessione dell'utente. Gira a ogni login e ogni JANITOR_SECONDS (main.py),
    anche se nessuno usa l'app."""
    s = get_settings()
    now = time.monotonic()
    with self._lock:
      self._sessions = {k: v for k, v in self._sessions.items() if now - v.last_used < s.jwt_ttl_hours * 3600}
      users = {v.username.lower() for v in self._sessions.values()}
    self.cache.prune(users)

  def activity(self, windows) -> dict:
    """Per le statistiche d'uso (app/usage.py): sessioni aperte, utenti distinti con una sessione e utenti distinti
    con una richiesta negli ultimi `seconds` per ogni finestra. Solo numeri, nessuno username esce di qui."""
    now = time.monotonic()
    with self._lock:
      sessions = list(self._sessions.values())
    return {
      "sessions": len(sessions),
      "users": len({s.username.lower() for s in sessions}),
      "users_within": [len({s.username.lower() for s in sessions if now - s.last_used < w}) for w in windows],
    }

  def logout(self, sid: str) -> None:
    """Chiude una sessione; se era l'ultima dell'utente, via anche le sue risposte in cache."""
    with self._lock:
      session = self._sessions.pop(sid, None)
      last = session is not None and all(s.username.lower() != session.username.lower() for s in self._sessions.values())
    if last:
      self.cache.drop_user(session.username)


store = SessionStore()
