import json

import asyncio
import logging

import pytest

from scripts.bacheca_fetch.fetch_bacheca import DEFAULT_PATTERN, download_attachments, filter_board, save_matches


def test_filter_board_matches_communication_for_day():
  entries = [
    {"titolo": "B: COMUNICAZIONI PER LUN. 12 OTT. (STU)", "id": 1},
    {"titolo": "Aggiornamento comunicazione per mar. 13 ott.", "id": 2},
    {"titolo": "Riunione docenti", "id": 3},
  ]

  matches = filter_board(entries, DEFAULT_PATTERN)

  assert [entry["id"] for entry in matches] == [1, 2]


def test_filter_board_searches_nested_fields():
  entries = [{"id": 1, "contenuto": {"oggetto": "Comunicazioni", "giorno": "ven 16 ott."}}]

  assert filter_board(entries, DEFAULT_PATTERN) == []
  assert filter_board(entries, r"COMUNICAZIONI.*VEN") == entries


def test_save_matches_writes_local_json(tmp_path, monkeypatch):
  monkeypatch.setenv("CLASSVIVA_BOARD_PATTERN", DEFAULT_PATTERN)
  output = tmp_path / "data" / "matches.json"

  save_matches(output, [{"id": 7, "titolo": "Comunicazioni per lun. 12 ott."}], DEFAULT_PATTERN)

  payload = json.loads(output.read_text(encoding="utf-8"))
  assert payload["count"] == 1
  assert payload["pattern"] == DEFAULT_PATTERN
  assert payload["matches"][0]["id"] == 7
  assert not output.with_suffix(".json.tmp").exists()


def test_download_attachments_saves_files_and_paths(tmp_path):
  class FakeUser:
    async def bacheca_leggi(self, codice, publication_id):
      assert (codice, publication_id) == ("CF", 37798175)

    async def bacheca_allega_(self, codice, content_id, attachment_number):
      assert (codice, content_id, attachment_number) == ("CF", 13409352, 1)
      return b"file-content"

  matches = [{
    "evtCode": "CF",
    "cntId": 13409352,
    "pubId": 37798175,
    "attachments": [{"fileName": "avviso.png", "attachNum": 1}],
  }]

  count = asyncio.run(download_attachments(FakeUser(), matches, tmp_path / "attachments"))

  assert count == 1
  saved = tmp_path / "attachments" / "13409352_1_avviso.png"
  assert saved.read_bytes() == b"file-content"
  assert matches[0]["downloaded_attachments"] == [str(saved)]


def test_attachment_names_cannot_leave_the_folder(tmp_path):
  """cntId, attachNum e fileName arrivano da ClasseViva: nessuna combinazione esce dalla cartella."""
  from scripts.bacheca_fetch.fetch_bacheca import _destination
  output = tmp_path / "attachments"
  cases = [
    ({"cntId": "../../fuori"}, {"fileName": "../../../avviso.png", "attachNum": 1}),
    ({"cntId": 7}, {"fileName": "avviso.png", "attachNum": "../../x"}),
    ({"cntId": ".."}, {"fileName": "..", "attachNum": ".."}),
  ]
  for match, attachment in cases:
    target = _destination(output, match, 1, attachment)
    assert target.parent == output and target.name not in ("", ".", ".."), target
  assert _destination(output, {"cntId": 13409352}, 1, {"fileName": "avviso.png", "attachNum": 1}).name == "13409352_1_avviso.png"


def test_download_attachments_skips_existing_files_and_failed_matches(tmp_path):
  from scripts.bacheca_fetch import fetch_bacheca

  class FakeUser:
    calls = []

    async def bacheca_leggi(self, codice, publication_id):
      self.calls.append(("leggi", publication_id))

    async def bacheca_allega_(self, codice, content_id, attachment_number):
      self.calls.append(("allega", content_id))
      return b"nuovo"

  output = tmp_path / "attachments"
  output.mkdir()
  (output / "1_1_vecchio.png").write_bytes(b"gia scaricato")
  matches = [
    {"evtCode": "CF", "cntId": 1, "pubId": 10, "attachments": [{"fileName": "vecchio.png", "attachNum": 1}]},
    {"evtCode": None, "cntId": 2, "pubId": None, "attachments": [{"fileName": "rotto.png", "attachNum": 1}]},
    {"evtCode": "CF", "cntId": 3, "pubId": 30, "attachments": [{"fileName": "nuovo.png", "attachNum": 1}]},
  ]
  user = FakeUser()
  count = asyncio.run(fetch_bacheca.download_attachments(user, matches, output))

  assert count == 1
  assert user.calls == [("leggi", 30), ("allega", 3)]  # il file già presente non si riscarica
  assert matches[0]["downloaded_attachments"] == [str(output / "1_1_vecchio.png")]
  assert matches[1]["downloaded_attachments"] == []  # comunicazione incompleta: saltata senza bloccare le altre
  assert (output / "3_1_nuovo.png").read_bytes() == b"nuovo"


def test_fetch_board_wraps_classeviva_errors(monkeypatch):
  import classeviva
  from classeviva import eccezioni
  from scripts.bacheca_fetch import fetch_bacheca

  class WrongPassword:
    def __init__(self, username, password):
      pass

    async def accedi(self):
      raise eccezioni.PasswordNonValida("password errata per S123X")

  monkeypatch.setattr(classeviva, "Utente", WrongPassword)
  try:
    asyncio.run(fetch_bacheca.fetch_board("S123X", "segreta"))
  except RuntimeError as exc:
    assert "PasswordNonValida" in str(exc) and "segreta" not in str(exc)
  else:
    raise AssertionError("doveva sollevare RuntimeError")


def test_periodic_cycle_survives_unexpected_errors(monkeypatch, caplog):
  from scripts.bacheca_fetch import run_periodic

  async def boom(args):
    raise KeyError("imprevisto")

  monkeypatch.setattr(run_periodic.fetch_bacheca, "main", boom)
  asyncio.run(run_periodic.cycle(["--output", "x.json"], with_ocr=False))  # non deve sollevare
  assert "Errore inatteso" in caplog.text


# ---------- sessione tenuta tra un giro e l'altro, fascia oraria ----------
class ServiceUser:
  """Utente finto del worker: conta istanze e login; `expire` fa rispondere alla bacheca come a una sessione chiusa."""
  created = logins = 0
  expire = 0
  fail = False

  def __init__(self, username, password):
    ServiceUser.created += 1
    self.id, self.password, self.inizio = username, password, None

  async def accedi(self):
    if self.inizio is None:
      ServiceUser.logins += 1
      self.inizio = "adesso"

  async def bacheca(self):
    from app import upstream
    from classeviva import eccezioni
    if ServiceUser.fail:
      raise eccezioni.ErroreHTTP("errore")
    if ServiceUser.expire:
      ServiceUser.expire -= 1
      upstream._local.status = 401  # come il GatedAdapter con la risposta vera
      raise eccezioni.ErroreHTTP("sessione scaduta")
    return [{"cntTitle": "avviso"}]


@pytest.fixture
def service_user(monkeypatch):
  import classeviva
  from scripts.bacheca_fetch import fetch_bacheca
  monkeypatch.setattr(classeviva, "Utente", ServiceUser)
  ServiceUser.created = ServiceUser.logins = ServiceUser.expire = 0
  ServiceUser.fail = False
  fetch_bacheca.forget_session()
  yield fetch_bacheca
  fetch_bacheca.forget_session()


def test_worker_keeps_its_session_between_cycles(service_user):
  for _ in range(3):
    asyncio.run(service_user.fetch_board("S123X", "segreta"))
  assert ServiceUser.created == 1 and ServiceUser.logins == 1


def test_worker_logs_in_again_when_classeviva_closed_the_session(service_user):
  asyncio.run(service_user.fetch_board("S123X", "segreta"))
  ServiceUser.expire = 1
  _, board = asyncio.run(service_user.fetch_board("S123X", "segreta"))
  assert board and ServiceUser.created == 1 and ServiceUser.logins == 2


def test_worker_starts_from_a_new_login_after_an_error(service_user):
  asyncio.run(service_user.fetch_board("S123X", "segreta"))
  ServiceUser.fail = True
  with pytest.raises(RuntimeError):
    asyncio.run(service_user.fetch_board("S123X", "segreta"))
  ServiceUser.fail = False
  asyncio.run(service_user.fetch_board("S123X", "segreta"))
  assert ServiceUser.created == 2


def test_worker_window():
  from datetime import time
  from scripts.bacheca_fetch.run_periodic import active
  start, end = time(6, 30), time(21, 0)
  assert not active(time(6, 29), start, end) and active(time(6, 30), start, end)
  assert active(time(20, 59), start, end) and not active(time(21, 0), start, end)
  assert active(time(23, 0), time(22, 0), time(2, 0)) and not active(time(3, 0), time(22, 0), time(2, 0))
  assert active(time(3, 0), start, start)  # inizio = fine: sempre attivo


def test_worker_makes_no_requests_outside_the_window(monkeypatch, service_user, caplog):
  from datetime import time
  from scripts.bacheca_fetch import run_periodic
  calls = []

  async def fetch(args):
    calls.append(args)
    return 0
  monkeypatch.setattr(run_periodic.fetch_bacheca, "main", fetch)
  caplog.set_level(logging.INFO, "skedoo.bacheca_fetch")
  window = run_periodic.Window(time(6, 30), time(21, 0))
  for now in (time(5, 0), time(23, 59), time(7, 0)):
    monkeypatch.setattr(run_periodic, "_now", lambda now=now: now)
    asyncio.run(run_periodic.scheduled_cycle(["--output", "x.json"], False, window))
  assert len(calls) == 1  # solo alle 7:00
  assert "Fuori dalla fascia 06:30-21:00" in caplog.text and "riprendo" in caplog.text


def test_worker_window_must_be_a_time(monkeypatch):
  from scripts.bacheca_fetch.run_periodic import _clock
  monkeypatch.setenv("BACHECA_FETCH_START", "6.30")
  with pytest.raises(ValueError):
    _clock("BACHECA_FETCH_START", "06:30")


def test_periodic_cycle_writes_its_status_for_the_debug_endpoint(monkeypatch, settings):
  from scripts.bacheca_fetch import run_periodic

  async def failing(args):
    run_periodic.fetch_bacheca.last_error = "Errore nel recupero della bacheca: rete assente"
    return 1

  monkeypatch.setattr(run_periodic.fetch_bacheca, "main", failing)
  asyncio.run(run_periodic.cycle(["--output", "x.json"], with_ocr=True))
  status = json.loads((settings.data_dir / "dati-bacheca" / "worker.json").read_text(encoding="utf-8"))
  assert status["bacheca"] == "errore (codice 1): Errore nel recupero della bacheca: rete assente"
  assert status["ocr"] == "non eseguito" and status["giro_finito_il"] >= status["giro_iniziato_il"]
