"""Agenda, lezioni di oggi, voti e assenze recenti con una sola richiesta (app/overview.py, CLASSEVIVA_OVERVIEW)."""
import logging
import time
from datetime import date

import pytest
from classeviva import eccezioni

import conftest
from app import classeviva, overview, upstream
from app.classeviva import store
from conftest import ABSENCES, AGENDA, GRADES, LESSONS, FakeUtente

TODAY = date(2026, 10, 6)  # il giorno delle lezioni finte (conftest.LESSONS)
WINDOW = ("2026-09-06", "2026-11-04")  # gli ultimi 30 giorni e i prossimi 30
UPCOMING = ("2026-10-06", "2026-11-04")  # i "prossimi giorni" del frontend (UPCOMING_WINDOW_DAYS)
RECENT = ("2026-09-06", "2026-10-06")  # le assenze di Profilo e Home (RECENT_DAYS)


@pytest.fixture
def today(monkeypatch):
  monkeypatch.setattr(overview, "today", lambda: TODAY)


@pytest.fixture
def on(settings, monkeypatch, today):
  monkeypatch.setattr(settings, "classeviva_overview", True)


@pytest.fixture
def stale(monkeypatch):
  """La lista dei voti non è mai "fresca": senza l'overview ogni /grades la richiederebbe."""
  monkeypatch.setitem(classeviva.FRESH_SECONDS, "voti", 0)


def get(client, auth, path):
  r = client.get(path, headers=auth)
  assert r.status_code == 200, r.text
  return r.json()


def home(client, auth):
  """Quello che la Home chiede e che può passare dall'overview: agenda dei prossimi giorni, lezioni e assenze recenti."""
  return (get(client, auth, f"/agenda?da={UPCOMING[0]}&a={UPCOMING[1]}"),
          get(client, auth, f"/lezioni?data={UPCOMING[0]}"),
          get(client, auth, f"/assenze?da={RECENT[0]}&a={RECENT[1]}"))


def calls():
  return [call[0] for call in FakeUtente.calls]


def test_off_by_default(client, auth, today):
  home(client, auth)
  assert calls() == ["agenda", "lezioni_giorno", "assenze_da_a"]


def test_one_request_for_the_home(client, auth, settings, monkeypatch, today):
  separate = home(client, auth)
  store.cache.clear()
  FakeUtente.calls.clear()
  monkeypatch.setattr(settings, "classeviva_overview", True)
  assert home(client, auth) == separate  # stesse risposte di prima...
  assert FakeUtente.calls == [("panoramica", *WINDOW)]  # ...con una richiesta invece di tre


def test_past_days_of_the_agenda_come_from_the_overview(client, auth, on):
  month = get(client, auth, "/agenda?da=2026-09-28&a=2026-11-01")["giorni"]  # ottobre nella schermata Agenda
  assert [day["data"] for day in month] == ["2026-10-05", "2026-10-06"]
  past = get(client, auth, "/agenda?da=2026-09-28&a=2026-10-05")["giorni"]
  assert [day["data"] for day in past] == ["2026-10-05"]  # solo i giorni chiesti
  assert calls() == ["panoramica"]


def test_ranges_outside_the_window_use_the_usual_requests(client, auth, on):
  get(client, auth, "/agenda?da=2026-08-31&a=2026-10-04")  # settembre: comincia prima della finestra
  get(client, auth, "/agenda?da=2026-10-26&a=2026-12-06")  # novembre: finisce dopo
  get(client, auth, "/lezioni?data=2026-10-05")  # il registro di ieri
  get(client, auth, "/assenze?da=2026-09-01&a=2026-10-06")
  get(client, auth, "/assenze")  # tutto l'anno: la pagina Presenze
  assert calls() == ["agenda", "agenda", "lezioni_giorno", "assenze_da_a", "assenze"]


def test_overview_keeps_only_what_is_needed(client, auth, on, monkeypatch):
  async def with_yesterday(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raw = conftest.overview_of(inizio, fine)
    yesterday = dict(LESSONS[0], evtId=40, evtDate="2026-10-05", lessonArg="argomento di ieri")
    return {**raw, "lessons": raw["lessons"] + [yesterday], "homeworks": [{"notes": "compiti della piattaforma"}]}
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", with_yesterday)
  home(client, auth)
  [cached] = [value for (_, method, _), (_, value) in store.cache._entries.items() if method == "panoramica_da_a"]
  assert set(cached) == {"agenda", "lessons", "grades", "events"}
  assert [lesson["evtId"] for lesson in cached["lessons"]] == [31, 32, 30]  # solo quelle di oggi
  everything = repr(list(store.cache._entries.values()))
  for text in ("nota disciplinare", "Salute", "argomento di ieri", "compiti della piattaforma"):
    assert text not in everything  # note, motivi delle assenze, lezioni passate, il resto della risposta


def test_unexpected_answer_falls_back_and_waits_an_hour(client, auth, on, monkeypatch, caplog):
  async def odd(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    return {"agenda": [], "lessons": [{"evtId": 1}]}  # lezione senza data: il registro sembrerebbe vuoto
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", odd)
  with caplog.at_level(logging.WARNING, "skedoo"):
    agenda, lessons, absences = home(client, auth)
  assert calls() == ["panoramica", "agenda", "lezioni_giorno", "assenze_da_a"]  # una prova, poi le richieste di sempre
  assert agenda["giorni"] and lessons["lezioni"] and absences["eventi"]  # i dati veri, non quelli strani
  assert "formato inatteso" in caplog.text and overview._off_until > time.monotonic() + 3500


def test_classeviva_error_falls_back(client, auth, on, monkeypatch):
  async def broken(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raise eccezioni.ErroreHTTP("errore")
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", broken)
  home(client, auth)
  assert calls() == ["panoramica", "agenda", "lezioni_giorno", "assenze_da_a"]


def test_no_extra_requests_while_classeviva_is_unavailable(client, auth, on, monkeypatch):
  async def unavailable(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raise upstream.UpstreamUnavailable(60, "429")
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", unavailable)
  r = client.get(f"/agenda?da={UPCOMING[0]}&a={UPCOMING[1]}", headers=auth)
  assert r.status_code == 503 and r.json()["code"] == "classeviva_unavailable"
  assert calls() == ["panoramica"]  # niente "piano B" mentre ClasseViva va lasciato in pace


def test_without_events_the_absences_use_the_usual_request(client, auth, on, monkeypatch):
  async def no_events(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    return {key: value for key, value in conftest.overview_of(inizio, fine).items() if key != "events"}
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", no_events)
  agenda, lessons, absences = home(client, auth)
  assert calls() == ["panoramica", "assenze_da_a"] and absences["eventi"]


def test_window_goes_back_30_days_and_stays_inside_the_school_year():
  assert overview.window(date(2026, 11, 17)) == (date(2026, 10, 18), date(2026, 12, 16))
  assert overview.window(date(2026, 9, 10)) == (date(2026, 9, 1), date(2026, 10, 9))  # non prima del 1° settembre
  assert overview.window(date(2027, 6, 1)) == (date(2027, 5, 2), date(2027, 6, 30))
  assert overview.window(date(2027, 6, 2)) is None  # finirebbe a luglio: richieste di sempre
  assert overview.window(date(2026, 7, 15)) is None  # estate


# ---------- voti: la lista dell'anno resta finché l'overview non vede cambiamenti ----------
def grade_calls():
  return calls().count("voti")


def test_grades_stay_while_the_overview_sees_no_change(client, auth, on, stale):
  first = get(client, auth, "/grades")
  assert calls() == ["voti", "materie"]  # la prima volta la lista dell'anno, senza un overview in più per confrontarla
  home(client, auth)  # l'overview arriva dopo la lista
  upstream.gate.stats.flush()
  assert get(client, auth, "/grades") == first
  assert grade_calls() == 1 and upstream.gate.stats.flush().get("voti_invariati") == 1


def test_grades_without_the_overview_follow_their_freshness(client, auth, today, stale):
  get(client, auth, "/grades")
  get(client, auth, "/grades")
  assert calls() == ["voti", "materie", "voti"]


NEW = dict(GRADES[0], evtId=50, evtDate="2026-10-06", displayValue="8", decimalValue=8.0)


@pytest.mark.parametrize("changed", [
  GRADES + [NEW],  # un voto nuovo
  [dict(grade, displayValue="6", decimalValue=6.0) if grade["evtId"] == 2 else grade for grade in GRADES],  # corretto
  [grade for grade in GRADES if grade["evtId"] != 2],  # cancellato
], ids=["nuovo", "corretto", "cancellato"])
def test_a_change_in_the_overview_asks_for_the_whole_list_again(client, auth, on, stale, monkeypatch, changed):
  get(client, auth, "/grades")
  monkeypatch.setattr(conftest, "GRADES", changed)  # su ClasseViva: nella lista dell'anno e nell'overview
  home(client, auth)
  upstream.gate.stats.flush()
  materie = get(client, auth, "/grades")["materie"]
  ids = {grade["id"] for subject in materie for grade in subject["voti"]}
  assert ids == {grade["evtId"] for grade in changed} and grade_calls() == 2
  assert upstream.gate.stats.flush().get("voti_cambiati") == 1
  get(client, auth, "/grades")
  assert grade_calls() == 2  # la lista nuova è più recente dell'overview: basta lei


def test_the_weight_written_differently_by_the_overview_is_not_a_change(client, auth, on, stale, monkeypatch):
  async def other_weights(self, inizio, fine):
    FakeUtente.calls.append(("panoramica", inizio, fine))
    raw = conftest.overview_of(inizio, fine)
    return {**raw, "grades": [dict(grade, weightFactor=grade["weightFactor"] * 100) for grade in raw["grades"]]}
  monkeypatch.setattr(FakeUtente, "panoramica_da_a", other_weights)
  get(client, auth, "/grades")
  home(client, auth)
  get(client, auth, "/grades")
  assert grade_calls() == 1


def test_after_6_hours_the_whole_list_is_asked_again(client, auth, on, stale, monkeypatch):
  get(client, auth, "/grades")
  real = time.monotonic
  monkeypatch.setattr(classeviva.time, "monotonic", lambda: real() + classeviva.RETENTION_SECONDS["voti"] + 1)
  get(client, auth, "/grades")
  assert grade_calls() == 2


def test_other_school_years_use_the_usual_request(client, auth, on, stale):
  get(client, auth, "/grades")
  home(client, auth)
  get(client, auth, "/grades?anno=25")
  assert ("voti", "25") in FakeUtente.calls


# ---------- scripts/check_overview.py ----------
class CheckUtente:
  """Per lo script: risposte separate e overview uguali, finché un test non cambia `overview_changes`."""
  overview_changes: dict = {}
  range_misses_one = False

  def __init__(self, username, password):
    pass

  async def accedi(self):
    pass

  async def agenda_da_a(self, da, a):
    return conftest.agenda_between(da, a)

  async def lezioni_giorno(self, giorno):
    return LESSONS

  async def voti(self, anno):
    assert anno == "26"
    return GRADES

  async def assenze(self):
    return ABSENCES

  async def assenze_da_a(self, da, a):
    return conftest.dated(ABSENCES, da, a)[1:] if CheckUtente.range_misses_one else conftest.dated(ABSENCES, da, a)

  async def panoramica_da_a(self, da, a):
    raw = conftest.overview_of(da, a)
    return {key: value for key, value in {**raw, **CheckUtente.overview_changes}.items() if value is not None}


@pytest.fixture
def check(monkeypatch, today):
  import asyncio
  import classeviva as library
  from scripts import check_overview
  monkeypatch.setattr(library, "Utente", CheckUtente)
  CheckUtente.overview_changes = {}
  CheckUtente.range_misses_one = False
  return lambda: asyncio.run(check_overview.check("S123X", "segreta"))


def test_check_script_says_when_everything_matches(check, capsys):
  assert check() == 0
  out = capsys.readouterr().out
  assert "Tutto uguale" in out and out.count("  uguali") == 6  # agenda prossima e passata, registro, voti, assenze x2
  assert "Finestra dell'overview: 2026-09-06 - 2026-11-04" in out and " KB, in memoria " in out
  assert out.count("voci con la richiesta di sempre") == 3  # quanti voti e quante assenze no


def test_check_script_reports_differences_without_content(check, capsys):
  changed = [dict(AGENDA[0], notes="testo diverso"), AGENDA[1]]  # una voce cambiata, una del passato mancante
  CheckUtente.overview_changes = {"agenda": changed, "grades": [dict(GRADES[1], displayValue="6")]}
  assert check() == 1
  out = capsys.readouterr().out
  assert "mancano nell'overview: 1 (id 9)" in out and "campo notes diverso in 1 voci" in out
  assert "campo displayValue diverso in 1 voci" in out
  for text in ("testo diverso", "Es. 4 pag 12", "ROSSI", "nota disciplinare", "Salute", "MATEMATICA"):
    assert text not in out  # mai il contenuto


def test_check_script_ignores_the_weight_and_notices_missing_events(check, capsys):
  in_window = conftest.dated(GRADES, *WINDOW)
  CheckUtente.overview_changes = {"grades": [dict(g, weightFactor=g["weightFactor"] * 100) for g in in_window],
                                  "events": None}
  assert check() == 1
  out = capsys.readouterr().out
  assert "weightFactor diverso" not in out and "assenze della finestra: l'overview non li contiene" in out

def test_check_script_warns_when_the_absences_by_range_differ(check, capsys):
  CheckUtente.range_misses_one = True  # Profilo e Home le usano anche con l'overview spento
  assert check() == 1
  out = capsys.readouterr().out
  assert "ATTENZIONE" in out and "Tutto uguale nell'overview" in out
