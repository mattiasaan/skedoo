"""Agenda dei prossimi giorni e lezioni di oggi con una sola richiesta (app/overview.py, CLASSEVIVA_OVERVIEW)."""
import logging
import time
from datetime import date

import pytest
from classeviva import eccezioni

from app import overview, upstream
from app.classeviva import store
from conftest import FakeUtente

TODAY = date(2026, 10, 6)  # il giorno delle lezioni finte (conftest.LESSONS)
SPAN = ("2026-10-06", "2026-11-04")  # 30 giorni da oggi, come i "prossimi giorni" del frontend


@pytest.fixture
def today(monkeypatch):
  monkeypatch.setattr(overview, "today", lambda: TODAY)


@pytest.fixture
def on(settings, monkeypatch, today):
  monkeypatch.setattr(settings, "classeviva_overview", True)


def home(client, auth):
  """Le due richieste della Home che possono passare dall'overview."""
  agenda = client.get(f"/agenda?da={SPAN[0]}&a={SPAN[1]}", headers=auth)
  lessons = client.get(f"/lezioni?data={SPAN[0]}", headers=auth)
  assert agenda.status_code == 200 and lessons.status_code == 200, (agenda.text, lessons.text)
  return agenda.json(), lessons.json()


def calls():
  return [call[0] for call in FakeUtente.calls]


def test_off_by_default(client, auth, today):
  home(client, auth)
  assert calls() == ["agenda", "lezioni_giorno"]


def test_one_request_for_the_upcoming_agenda_and_the_lessons_of_today(client, auth, settings, monkeypatch, today):
  separate = home(client, auth)
  store.cache.clear()
  FakeUtente.calls.clear()
  monkeypatch.setattr(settings, "classeviva_overview", True)
  assert home(client, auth) == separate  # stesse risposte di prima...
  assert FakeUtente.calls == [("panoramica", *SPAN)]  # ...con una richiesta invece di due


def test_other_ranges_and_days_use_the_usual_requests(client, auth, on):
  assert client.get("/agenda?da=2026-09-28&a=2026-11-01", headers=auth).status_code == 200  # un mese dell'Agenda
  assert client.get("/lezioni?data=2026-10-05", headers=auth).status_code == 200  # il registro di ieri
  assert calls() == ["agenda", "lezioni_giorno"]


def test_overview_keeps_only_agenda_and_lessons_in_memory(client, auth, on):
  home(client, auth)
  [cached] = [value for (_, method, _), (_, value) in store.cache._entries.items() if method == "panoramica_da_a"]
  assert set(cached) == {"agenda", "lessons"}
  everything = repr(list(store.cache._entries.values()))
  assert "nota disciplinare" not in everything and "Salute" not in everything  # note e motivi delle assenze


def test_unexpected_answer_falls_back_and_waits_an_hour(client, auth, on, monkeypatch, caplog):
  async def odd(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    return {"agenda": [], "lessons": [{"evtId": 1}]}  # lezione senza data: il registro sembrerebbe vuoto
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", odd)
  with caplog.at_level(logging.WARNING, "skedoo"):
    agenda, lessons = home(client, auth)
  assert calls() == ["panoramica", "agenda", "lezioni_giorno"]  # una prova, poi le richieste di sempre
  assert agenda["giorni"] and lessons["lezioni"]  # i dati veri, non quelli strani
  assert "formato inatteso" in caplog.text and overview._off_until > time.monotonic() + 3500


def test_classeviva_error_falls_back(client, auth, on, monkeypatch):
  async def broken(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raise eccezioni.ErroreHTTP("errore")
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", broken)
  home(client, auth)
  assert calls() == ["panoramica", "agenda", "lezioni_giorno"]


def test_no_extra_requests_while_classeviva_is_unavailable(client, auth, on, monkeypatch):
  async def unavailable(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raise upstream.UpstreamUnavailable(60, "429")
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", unavailable)
  r = client.get(f"/agenda?da={SPAN[0]}&a={SPAN[1]}", headers=auth)
  assert r.status_code == 503 and r.json()["code"] == "classeviva_unavailable"
  assert calls() == ["panoramica"]  # niente "piano B" mentre ClasseViva va lasciato in pace


def test_window_stays_inside_the_school_year():
  assert overview.window(date(2026, 11, 17)) == (date(2026, 11, 17), date(2026, 12, 16))
  assert overview.window(date(2027, 6, 1)) == (date(2027, 6, 1), date(2027, 6, 30))
  assert overview.window(date(2027, 6, 2)) is None  # finirebbe a luglio: richieste di sempre
  assert overview.window(date(2026, 7, 15)) is None  # estate


# ---------- scripts/check_overview.py ----------
class CheckUtente:
  """Per lo script: risposte separate e overview, uguali finché un test non cambia `overview_agenda`/`overview_grades`
  o non rende `year_fails` vero (l'overview dell'anno fallisce)."""
  overview_agenda = None
  overview_grades = None
  year_fails = False

  def __init__(self, username, password):
    pass

  async def accedi(self):
    pass

  async def agenda_da_a(self, da, a):
    from conftest import AGENDA
    return AGENDA

  async def lezioni_giorno(self, giorno):
    from conftest import LESSONS
    return LESSONS

  async def voti(self, anno):
    from conftest import GRADES
    assert anno == "26"
    return GRADES

  async def assenze(self):
    from conftest import ABSENCES
    return ABSENCES

  async def panoramica_da_a(self, da, a):
    from conftest import ABSENCES, AGENDA, GRADES, LESSONS
    if da == "2026-09-01" and CheckUtente.year_fails:
      raise eccezioni.ErroreHTTP("intervallo troppo lungo")
    agenda = AGENDA if CheckUtente.overview_agenda is None else CheckUtente.overview_agenda
    grades = GRADES if CheckUtente.overview_grades is None else CheckUtente.overview_grades
    return {"agenda": agenda, "lessons": LESSONS, "grades": grades, "events": ABSENCES,
            "notes": {"NTCL": [{"evtId": 99, "evtText": "nota disciplinare"}]}}


@pytest.fixture
def check(monkeypatch, today):
  import asyncio
  import classeviva
  from scripts import check_overview
  monkeypatch.setattr(classeviva, "Utente", CheckUtente)
  CheckUtente.overview_agenda = CheckUtente.overview_grades = None
  CheckUtente.year_fails = False
  return lambda **kwargs: asyncio.run(check_overview.check("S123X", "segreta", **kwargs))


def test_check_script_says_when_everything_matches(check, capsys):
  assert check() == 0
  out = capsys.readouterr().out
  assert "Tutto uguale" in out and out.count("  uguali") == 2


def test_check_script_reports_differences_without_content(check, capsys):
  from conftest import AGENDA
  changed = [dict(AGENDA[0], notes="testo diverso"), AGENDA[1]]  # una voce cambiata, una mancante
  CheckUtente.overview_agenda = changed
  assert check() == 1
  out = capsys.readouterr().out
  assert "mancano nell'overview: 1 (id 9)" in out and "campo notes diverso in 1 voci" in out
  assert "testo diverso" not in out and "Es. 4 pag 12" not in out and "ROSSI" not in out  # mai il contenuto


def test_check_script_year_compares_grades_and_absences_without_counting_them(check, capsys):
  assert check(year=True) == 0
  out = capsys.readouterr().out
  assert "Overview dell'anno (2026-09-01 - 2026-11-04)" in out and out.count("  uguali") == 4
  assert "overview dell'anno: " in out and " KB, in memoria " in out  # tempo, dimensione e memoria
  assert out.count("voci con la richiesta di sempre") == 2  # quanti voti e quante assenze no: solo agenda e registro
  assert "nota disciplinare" not in out and "Salute" not in out and "MATEMATICA" not in out


def test_check_script_year_reports_grade_differences(check, capsys):
  from conftest import GRADES
  CheckUtente.overview_grades = [dict(GRADES[0], displayValue="6")] + GRADES[2:]  # un voto cambiato, uno mancante
  assert check(year=True) == 0  # il verdetto su CLASSEVIVA_OVERVIEW riguarda solo i prossimi 30 giorni
  out = capsys.readouterr().out
  assert f"mancano nell'overview: 1 (id {GRADES[1]['evtId']})" in out and "campo displayValue diverso in 1 voci" in out


def test_check_script_year_survives_a_refused_range(check, capsys):
  CheckUtente.year_fails = True
  assert check(year=True) == 0
  out = capsys.readouterr().out
  assert "richiesta a ClasseViva fallita: ErroreHTTP" in out and "intervallo troppo lungo" not in out
  assert "Tutto uguale" in out
