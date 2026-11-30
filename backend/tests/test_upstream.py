"""Uscita verso ClasseViva (app/upstream.py): interruttore, budget di richieste e login, contatori."""
import asyncio
import logging
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone

import pytest
import requests
from requests.adapters import HTTPAdapter
from requests.structures import CaseInsensitiveDict

from app import upstream

REST = "https://web.spaggiari.eu/rest/w1/students/1/grades"
LOGIN = "https://web.spaggiari.eu/home/app/default/login.php?target=&mode="
AKAMAI_PAGE = (b"<HTML><HEAD>\n<TITLE>Access Denied</TITLE>\n</HEAD><BODY>\n<H1>Access Denied</H1>\n"
               b"Reference&#32;&#35;18&#46;cab62417\n<P>https&#58;&#47;&#47;errors&#46;edgesuite&#46;net&#47;18</P>"
               b"\n</BODY>\n</HTML>")


def response(status=200, body=b"{}", headers=None):
  r = requests.Response()
  r.status_code = status
  r._content, r._content_consumed = body, True  # come una risposta non in streaming già letta
  r.headers = CaseInsensitiveDict(headers or {"content-type": "application/json"})
  return r


@pytest.fixture
def fake(monkeypatch, settings):
  """Le risposte (o eccezioni) che "ClasseViva" restituisce, in ordine; conta le richieste partite davvero."""
  state = {"replies": [], "sent": 0, "sleeps": []}

  def send(self, request, **kwargs):
    state["sent"] += 1
    reply = state["replies"].pop(0) if state["replies"] else response()
    if isinstance(reply, Exception):
      raise reply
    return reply

  monkeypatch.setattr(HTTPAdapter, "send", send)
  monkeypatch.setattr(upstream.time, "sleep", state["sleeps"].append)
  upstream.reset()
  yield state
  upstream.reset()


def get(url=REST):
  return upstream.GatedAdapter().send(requests.Request("GET", url).prepare())


def later(monkeypatch, seconds):
  real = upstream.time.monotonic
  monkeypatch.setattr(upstream.time, "monotonic", lambda: real() + seconds)


def test_akamai_block_pauses_every_request(fake, caplog):
  fake["replies"].append(response(403, AKAMAI_PAGE.replace(b"&#46;", b"."), {"content-type": "text/html"}))
  with caplog.at_level(logging.ERROR, "skedoo"), pytest.raises(upstream.UpstreamUnavailable) as e:
    get()
  assert e.value.retry_after == upstream.BLOCK_SECONDS and "BLOCCATO" in caplog.text
  with pytest.raises(upstream.UpstreamUnavailable):
    get()
  assert fake["sent"] == 1  # con l'interruttore aperto non parte niente
  assert upstream.gate.stats.flush() == {"richieste": 1, "bloccate": 1, "rifiutate": 1}


def test_akamai_page_with_escaped_reference_is_recognised(fake):
  fake["replies"].append(response(403, AKAMAI_PAGE, {"content-type": "text/html"}))
  with pytest.raises(upstream.UpstreamUnavailable):
    get()


def test_repeated_block_doubles_the_pause(fake, monkeypatch):
  page = response(403, AKAMAI_PAGE, {"content-type": "text/html"})
  fake["replies"].append(page)
  with pytest.raises(upstream.UpstreamUnavailable):
    get()
  later(monkeypatch, upstream.BLOCK_SECONDS + 1)
  fake["replies"].append(response(403, AKAMAI_PAGE, {"content-type": "text/html"}))
  with pytest.raises(upstream.UpstreamUnavailable) as e:
    get()
  assert e.value.retry_after == 2 * upstream.BLOCK_SECONDS


def test_classeviva_403_is_not_a_block(fake):
  # sessione scaduta: 403 di ClasseViva, in JSON. Deve arrivare a chi ha chiamato (che rifà il login)
  assert get().status_code == 200
  fake["replies"].append(response(403, b'{"error": "auth"}'))
  assert get().status_code == 403 and upstream.last_status() == 403
  assert not upstream.gate.breaker.is_open()


def test_429_pauses_for_retry_after(fake):
  fake["replies"].append(response(429, b"", {"retry-after": "120"}))
  with pytest.raises(upstream.UpstreamUnavailable) as e:
    get()
  assert e.value.retry_after == 120 and 115 < upstream.gate.breaker.remaining() <= 120


def test_429_without_retry_after_and_with_a_date(fake):
  fake["replies"].append(response(429, b""))
  with pytest.raises(upstream.UpstreamUnavailable) as e:
    get()
  assert e.value.retry_after == upstream.THROTTLE_SECONDS
  when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=300), usegmt=True)
  assert 290 <= upstream.retry_after(response(429, b"", {"retry-after": when})) <= 300


def test_repeated_server_errors_open_the_breaker(fake, monkeypatch):
  fake["replies"] += [response(500)] * (upstream.FAILURES - 1)
  for _ in range(upstream.FAILURES - 1):
    assert get().status_code == 500  # i 5xx arrivano a chi ha chiamato
  assert not upstream.gate.breaker.is_open()
  fake["replies"].append(requests.ConnectionError("rete"))  # anche gli errori di rete contano
  with pytest.raises(requests.ConnectionError):
    get()
  assert upstream.gate.breaker.remaining() == pytest.approx(upstream.DOWN_SECONDS, abs=1)
  later(monkeypatch, upstream.DOWN_SECONDS + 1)
  assert get().status_code == 200  # dopo la pausa si riprova; una risposta buona azzera tutto
  assert upstream.gate.breaker.success() is False


def test_good_answers_reset_the_failure_count(fake):
  fake["replies"] += [response(500)] * (upstream.FAILURES - 1) + [response(200)] + [response(500)]
  for _ in range(upstream.FAILURES + 1):
    get()
  assert not upstream.gate.breaker.is_open()


def test_request_budget_waits_then_refuses(fake, settings, monkeypatch):
  monkeypatch.setattr(settings, "upstream_burst", 2)
  monkeypatch.setattr(settings, "upstream_rate_per_second", 1)
  monkeypatch.setattr(settings, "upstream_max_wait_seconds", 1.5)
  upstream.reset()
  get(), get()
  assert fake["sleeps"] == []  # il picco passa subito
  get()
  assert fake["sleeps"] == [pytest.approx(1, abs=0.1)]  # poi si aspetta il turno...
  with pytest.raises(upstream.UpstreamBusy):
    get()  # ...ma non oltre l'attesa massima (il prossimo turno è a ~2 secondi)
  assert fake["sent"] == 3


def test_login_budget_is_separate_and_stricter(fake, settings, monkeypatch):
  monkeypatch.setattr(settings, "upstream_logins_per_minute", 3)  # uno alla volta, uno ogni 20 secondi
  upstream.reset()
  get(LOGIN)
  with pytest.raises(upstream.UpstreamBusy):
    get(LOGIN)
  assert get().status_code == 200  # le altre richieste passano
  assert upstream.gate.stats.flush()["login"] == 1


def test_slot_limits_calls_in_progress(fake, settings, monkeypatch):
  monkeypatch.setattr(settings, "upstream_max_concurrent", 1)
  monkeypatch.setattr(settings, "upstream_max_wait_seconds", 0.05)
  upstream.reset()

  async def run():
    async with upstream.slot():
      with pytest.raises(upstream.UpstreamBusy):
        async with upstream.slot():
          pass
    async with upstream.slot():  # liberato: si entra di nuovo
      return True

  assert asyncio.run(run())


def test_stats_are_logged_without_personal_data(fake, caplog):
  get()
  fake["replies"].append(response(404))
  get()
  with caplog.at_level(logging.INFO, "skedoo"):
    upstream.log_stats()
    upstream.log_stats()  # niente di nuovo: nessuna riga
  lines = [r.getMessage() for r in caplog.records]
  assert lines == ["ClasseViva: 4xx=1 ok=1 richieste=2"]


def test_attach_mounts_the_gate_on_the_classeviva_session():
  from classeviva import Utente
  utente = Utente("S1234567X", "x")
  upstream.attach(utente)
  assert isinstance(utente._sessione.get_adapter(REST), upstream.GatedAdapter)


# ---------- con l'API: nuovo login solo per una sessione scaduta, 503 quando ClasseViva non va chiamato ----------
def answers(monkeypatch, *replies):
  """FakeUtente.voti risponde in ordine: un codice HTTP (ErroreHTTP con quello come ultimo status), un'eccezione o i
  voti ("ok")."""
  from conftest import GRADES, FakeUtente
  from classeviva import eccezioni
  queue = list(replies)

  async def voti(self, anno):
    FakeUtente.calls.append(("voti", anno))
    reply = queue.pop(0)
    if isinstance(reply, int):
      upstream._local.status = reply  # come il GatedAdapter con la risposta vera (stesso thread di _run)
      raise eccezioni.ErroreHTTP("errore")
    if isinstance(reply, Exception):
      raise reply
    return GRADES
  monkeypatch.setattr(FakeUtente, "voti", voti)


def grade_calls():
  from conftest import FakeUtente
  return sum(call[0] == "voti" for call in FakeUtente.calls)


def test_expired_classeviva_session_logs_in_again_once(client, auth, monkeypatch):
  answers(monkeypatch, 401, "ok")
  assert client.get("/grades", headers=auth).status_code == 200
  assert grade_calls() == 2


@pytest.mark.parametrize("status", [500, 503, 404, 400])
def test_no_new_attempt_on_other_classeviva_errors(client, auth, monkeypatch, status):
  answers(monkeypatch, status)
  r = client.get("/grades", headers=auth)
  assert r.status_code == 502 and r.json()["code"] == "classeviva_error"
  assert grade_calls() == 1  # una sola richiesta e nessun nuovo login


def test_unavailable_and_busy_are_503_with_retry_after(client, auth, monkeypatch):
  answers(monkeypatch, upstream.UpstreamUnavailable(1800, "blocco di Akamai"), upstream.UpstreamBusy(5, "coda piena"))
  r = client.get("/grades", headers=auth)
  assert r.status_code == 503 and r.json()["code"] == "classeviva_unavailable" and r.headers["retry-after"] == "1800"
  assert "Akamai" not in r.text  # il motivo resta nel log
  r = client.get("/grades", headers=auth)  # gli errori non restano in cache: si richiede
  assert r.status_code == 503 and r.json()["code"] == "busy" and r.headers["retry-after"] == "5"
  assert grade_calls() == 2


def test_login_while_classeviva_is_unavailable_is_not_a_wrong_password(client, monkeypatch):
  from app.classeviva import store
  from app.security import limiter
  from conftest import FakeUtente

  async def unavailable(self):
    raise upstream.UpstreamUnavailable(60, "429")
  monkeypatch.setattr(FakeUtente, "accedi", unavailable)
  for _ in range(3):
    r = client.post("/auth/login", json={"username": "S123X", "password": "good"})
    assert r.status_code == 503 and r.json()["code"] == "classeviva_unavailable"
  assert limiter.count("fail:testclient|s123x", 15 * 60) == 0  # non conta come password sbagliata
  assert not store._sessions


def test_real_login_blocked_by_akamai_is_503_after_one_request(fake):
  # Classeviva.py vero (non FakeUtente): solo l'HTTP è finto
  from app.classeviva import store
  from app.errors import AppError
  fake["replies"].append(response(403, AKAMAI_PAGE, {"content-type": "text/html"}))
  for _ in range(2):
    with pytest.raises(AppError) as e:
      asyncio.run(store.login("S1234567X", "password"))
    assert e.value.status == 503 and e.value.code == "classeviva_unavailable"
  assert fake["sent"] == 1 and not store._sessions
