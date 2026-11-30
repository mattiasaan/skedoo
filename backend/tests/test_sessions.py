"""Sessioni ClasseViva tenute oltre i 90 minuti di Classeviva.py (CLASSEVIVA_SESSION_MAX_MINUTES)."""
import asyncio
import logging
import threading
import time
from datetime import timedelta

import pytest
import requests
from classeviva import eccezioni

from app import classeviva, upstream
from app.classeviva import ActiveSession, CvSession, ResponseCache, store
from app.errors import AppError
from app.security import decode_token
from conftest import GRADES, SUBJECTS, login


class LibraryUtente:
  """Come Classeviva.py: `connesso` = login meno di 90 minuti fa, ogni metodo rifà il login se non è connesso.
  `replies`: cosa risponde `voti`, in ordine (un codice HTTP, un'eccezione o "ok")."""
  logins = 0
  grade_calls = 0
  replies: list = []

  def __init__(self, id_, password):
    self.id, self.password, self.inizio, self._dati, self._id = id_, password, None, {}, "4242"
    self._sessione = requests.Session()

  @property
  def connesso(self):
    return self.inizio is not None and (classeviva.utcnow() - self.inizio).total_seconds() < 5400

  async def accedi(self):
    if self.connesso:
      return
    if self.password != "good":
      raise eccezioni.PasswordNonValida("no")
    LibraryUtente.logins += 1
    self.inizio = classeviva.utcnow()

  async def carta(self):
    if not self.connesso:
      await self.accedi()
    return {"card": {"firstName": "Mario", "lastName": "Rossi"}}

  async def materie(self):
    if not self.connesso:
      await self.accedi()
    return SUBJECTS

  async def voti(self, anno):
    if not self.connesso:
      await self.accedi()
    LibraryUtente.grade_calls += 1
    reply = LibraryUtente.replies.pop(0) if LibraryUtente.replies else "ok"
    upstream._local.status = reply if isinstance(reply, int) else 200
    if isinstance(reply, int):
      raise eccezioni.ErroreHTTP("errore")
    if isinstance(reply, Exception):
      raise reply
    return GRADES


@pytest.fixture
def clock(monkeypatch):
  """`clock(minuti)` manda avanti sia l'orologio del server sia quello che legge Classeviva.py."""
  offset = [0.0]
  real_monotonic, real_utcnow = time.monotonic, classeviva.utcnow
  monkeypatch.setattr(classeviva.time, "monotonic", lambda: real_monotonic() + offset[0])
  monkeypatch.setattr(classeviva, "utcnow", lambda: real_utcnow() + timedelta(seconds=offset[0]))

  def advance(minutes):
    offset[0] += minutes * 60
  return advance


@pytest.fixture
def auth(client, monkeypatch):
  monkeypatch.setattr(classeviva, "Utente", LibraryUtente)
  LibraryUtente.logins = LibraryUtente.grade_calls = 0
  LibraryUtente.replies = []
  headers = login(client)
  assert LibraryUtente.logins == 1
  return headers


def grades(client, auth):
  return client.get("/grades", headers=auth)


def test_session_is_reused_beyond_the_90_minutes_of_the_library(client, auth, clock):
  clock(100)
  assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 1  # 3 richieste e circa un secondo risparmiati
  assert upstream.gate.stats.flush()["sessioni_lunghe_ok"] >= 1


def test_session_older_than_the_maximum_logs_in_again(client, auth, clock):
  clock(4 * 60 + 1)
  assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 2


def test_maximum_of_90_minutes_behaves_like_the_library(client, auth, clock, settings, monkeypatch):
  monkeypatch.setattr(settings, "classeviva_session_max_minutes", 90)
  clock(100)
  assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 2


def test_long_session_closed_by_classeviva_logs_in_again_once(client, auth, clock, caplog):
  clock(100)
  LibraryUtente.replies = [401]
  with caplog.at_level(logging.INFO, "skedoo"):
    assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 2 and LibraryUtente.grade_calls == 2
  assert "chiusa da ClasseViva dopo 100 minuti dal login (tenuta oltre i 90 della libreria)" in caplog.text


def test_long_session_with_an_answer_the_library_cannot_read_counts_as_closed(client, auth, clock):
  clock(100)
  LibraryUtente.replies = [ValueError("pagina di login al posto del JSON")]
  assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 2 and LibraryUtente.grade_calls == 2


@pytest.mark.parametrize("reply", [500, 503, upstream.UpstreamUnavailable(60, "429"), requests.ConnectionError("rete")])
def test_no_new_attempt_when_classeviva_is_struggling_even_with_a_long_session(client, auth, clock, reply):
  clock(100)
  LibraryUtente.replies = [reply]
  assert grades(client, auth).status_code in (502, 503)
  assert LibraryUtente.logins == 1 and LibraryUtente.grade_calls == 1


def test_odd_answer_on_a_young_session_is_just_an_error(client, auth, clock):
  clock(10)  # oltre i 5 minuti di cache dei voti, ma la sessione è giovane
  LibraryUtente.replies = [ValueError("strano")]
  assert grades(client, auth).status_code == 502
  assert LibraryUtente.logins == 1 and LibraryUtente.grade_calls == 1


def test_the_clock_restarts_from_the_new_login(client, auth, clock):
  clock(100)
  LibraryUtente.replies = [401]  # nuovo login al minuto 100
  grades(client, auth)
  clock(4 * 60 - 10)  # 330 minuti dal primo login, 230 dal secondo: ancora entro il massimo
  assert grades(client, auth).status_code == 200
  assert LibraryUtente.logins == 2


def active_session(auth):
  token = decode_token(auth["Authorization"].split()[1])
  return ActiveSession(store.get(token.sid, token.username), token.key, token.auth_time)


def test_downloads_never_use_long_sessions(client, auth, clock):
  session = active_session(auth)
  upstream.reset()  # il semaforo dei posti nasce nel loop di questo test
  asyncio.run(session.connection())
  assert LibraryUtente.logins == 1  # sessione giovane: si usa quella che c'è
  clock(100)
  asyncio.run(session.connection())
  assert LibraryUtente.logins == 2  # oltre i 90 minuti: login nuovo, come la libreria


def test_waiting_for_your_own_turn_leaves_the_server_slots_to_others(settings, monkeypatch):
  """Le chiamate di un utente a ClasseViva vanno una alla volta. Chi aspetta il proprio turno non deve tenere uno dei
  posti di tutto il server (upstream_max_concurrent): all'apertura dell'app ogni utente ne chiede diverse insieme."""
  monkeypatch.setattr(settings, "upstream_max_concurrent", 2)
  monkeypatch.setattr(settings, "upstream_max_wait_seconds", 0.5)
  upstream.reset()
  release = threading.Event()

  class Utente:
    inizio, password = None, ""

    async def lenta(self):
      release.wait(5)
      return "lenta"

    async def veloce(self):
      return "veloce"

  student, other = CvSession("S1111111X", Utente()), CvSession("S2222222X", Utente())

  async def run():
    first = asyncio.create_task(student._fetch("lenta", (), None))
    await asyncio.sleep(0.05)
    second = asyncio.create_task(student._fetch("veloce", (), None))  # aspetta che finisca la prima
    await asyncio.sleep(0.05)
    try:
      return await other._fetch("veloce", (), None), await first, await second
    finally:
      release.set()

  assert asyncio.run(run()) == ("veloce", "lenta", "veloce")


def test_rate_limited_user_gets_the_copy_kept_in_memory(monkeypatch):
  """Oltre RATE_LIMIT_UPSTREAM la risposta vecchia ancora conservata vale più di un 429."""
  cache, now = ResponseCache(), [1000.0]
  monkeypatch.setattr(classeviva.time, "monotonic", lambda: now[0])

  async def fresh():
    return "voti di prima"

  async def limited():
    raise AppError(429, "rate_limited", "Troppe richieste, riprova tra poco")

  async def run():
    await cache.get("S1111111X", "voti", ("26",), fresh)
    now[0] += 10 * 60  # oltre i 5 minuti di fresco dei voti, dentro le 6 ore di conservazione
    return await cache.get("S1111111X", "voti", ("26",), limited)

  assert asyncio.run(run()) == "voti di prima"
