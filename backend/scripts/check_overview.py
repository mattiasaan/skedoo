"""Confronta l'overview di ClasseViva con l'agenda e il registro di oggi, con un account vero.

Serve prima di attivare CLASSEVIVA_OVERVIEW=true (app/overview.py): l'overview dei prossimi 30 giorni deve contenere
esattamente le stesse voci dell'agenda (agendav2) e lo stesso registro di oggi, con gli stessi valori nei campi che
Skedoo usa. Stampa solo conteggi, id e nomi dei campi diversi, mai il contenuto (compiti, docenti, argomenti).

Dalla cartella backend:

    python -m scripts.check_overview --username S1234567X
    python -m scripts.check_overview --username S1234567X --year

La password si chiede a terminale (oppure CLASSVIVA_PASSWORD). Fa 6 richieste a ClasseViva: login (3), agenda,
registro di oggi e overview. Conviene provarlo più di una volta, in giorni di scuola con compiti e verifiche in
agenda e nel pomeriggio, quando il registro di oggi è già firmato.

Con --year prova anche l'overview dell'anno scolastico (dal 1° settembre ai prossimi 30 giorni), che conterrebbe anche
tutti i voti e le assenze: li confronta con le richieste di sempre e stampa tempo, dimensione e memoria di ogni risposta,
per capire se conviene leggere tutto con una richiesta sola. Sono 3 richieste in più: voti, assenze e overview
dell'anno. Di voti e assenze non stampa nemmeno quanti sono, solo le voci che mancano e i campi diversi.
"""
import argparse
import asyncio
import getpass
import json
import os
import sys
import time
from datetime import date

from app import overview
from app.classeviva import keep_agenda_and_lessons, without_absence_reasons
from app.upstream import attach

# i campi che leggono app/agenda.py, app/lessons.py, app/grades.py e app/absences.py
AGENDA_FIELDS = ("evtCode", "evtDatetimeBegin", "evtDatetimeEnd", "isFullDay", "subjectDesc", "authorName", "notes")
LESSON_FIELDS = ("evtDate", "evtCode", "evtHPos", "evtDuration", "subjectDesc", "authorName", "lessonType", "lessonArg")
GRADE_FIELDS = ("evtDate", "subjectId", "subjectDesc", "subjectCode", "displayValue", "decimalValue", "componentDesc",
                "periodPos", "periodDesc", "weightFactor", "notesForFamily", "color", "canceled", "noAverage")
ABSENCE_FIELDS = ("evtDate", "evtCode", "evtHPos", "isJustified", "hoursAbsence")


def compare(name: str, usual: list, from_overview: list, fields: tuple[str, ...], totals: bool = True) -> bool:
  """True se le due liste hanno le stesse voci (per evtId) con gli stessi valori in `fields`."""
  def by_id(items):
    return {item.get("evtId"): item for item in items if isinstance(item, dict)}
  a, b = by_id(usual), by_id(from_overview)
  missing, extra = sorted(set(a) - set(b), key=str), sorted(set(b) - set(a), key=str)
  different: dict[str, int] = {}
  for evt_id in set(a) & set(b):
    for field in fields:
      if a[evt_id].get(field) != b[evt_id].get(field):
        different[field] = different.get(field, 0) + 1
  print(f"{name}: {len(a)} voci con la richiesta di sempre, {len(b)} nell'overview" if totals else f"{name}:")
  if missing:
    print(f"  mancano nell'overview: {len(missing)} (id {', '.join(map(str, missing[:10]))})")
  if extra:
    print(f"  solo nell'overview: {len(extra)} (id {', '.join(map(str, extra[:10]))})")
  for field, count in sorted(different.items()):
    print(f"  campo {field} diverso in {count} voci")
  same = not (missing or extra or different)
  print("  uguali" if same else "  DIVERSE")
  return same


def memory(obj) -> int:
  """Byte che l'oggetto occupa in memoria (stima: gli oggetti condivisi si contano una volta)."""
  seen: set[int] = set()

  def size(o) -> int:
    if id(o) in seen:
      return 0
    seen.add(id(o))
    total = sys.getsizeof(o)
    if isinstance(o, dict):
      total += sum(size(k) + size(v) for k, v in o.items())
    elif isinstance(o, (list, tuple)):
      total += sum(size(item) for item in o)
    return total
  return size(obj)


def keep_year(raw):
  """Quello che la cache terrebbe dell'overview dell'anno: tutto tranne note disciplinari e motivi delle assenze."""
  if not isinstance(raw, dict):
    return raw
  return without_absence_reasons({key: value for key, value in raw.items() if key != "notes"})


class Timings:
  """Tempo, dimensione della risposta e memoria nella cache del server per ogni richiesta."""

  def __init__(self):
    self.rows: list[tuple[str, float, object]] = []

  async def run(self, label: str, call, keep=None):
    start = time.perf_counter()
    result = await call
    self.rows.append((label, time.perf_counter() - start, keep(result) if keep else result))
    return result

  def print(self) -> None:
    print("\nTempi e dimensioni (JSON ricevuto; memoria = quanto terrebbe la cache del server per un utente):")
    for label, seconds, kept in self.rows:
      sizes = "" if kept is None else (f", {len(json.dumps(kept, ensure_ascii=False).encode()) / 1024:.0f} KB"
                                       f", in memoria {memory(kept) / 1024:.0f} KB")
      print(f"  {label}: {seconds * 1000:.0f} ms{sizes}")


async def check_year(user, today: date, end: date, timings: Timings) -> None:
  """Overview dal 1° settembre: voti e assenze uguali a quelli delle richieste di sempre?"""
  start = date(today.year if today.month >= 9 else today.year - 1, 9, 1)
  print(f"\nOverview dell'anno ({start.isoformat()} - {end.isoformat()}), con dentro voti e assenze")
  try:
    grades = await timings.run("voti", user.voti(f"{start.year % 100:02d}"))
    absences = await timings.run("assenze", user.assenze(), without_absence_reasons)
    raw = await timings.run("overview dell'anno", user.panoramica_da_a(start.isoformat(), end.isoformat()), keep_year)
  except Exception as exc:  # il messaggio può contenere la risposta di ClasseViva: solo il tipo
    print(f"  richiesta a ClasseViva fallita: {exc.__class__.__name__}")
    return
  if not isinstance(raw, dict):
    print("  formato inatteso")
    return
  print(f"  contiene: {', '.join(sorted(raw))}")
  print(f"  lezioni firmate: {len(raw.get('lessons') or [])}, voci d'agenda: {len(raw.get('agenda') or [])}")
  compare("  voti", grades, raw.get("grades") or [], GRADE_FIELDS, totals=False)
  compare("  assenze", absences, raw.get("events") or [], ABSENCE_FIELDS, totals=False)


async def check(username: str, password: str, year: bool = False) -> int:
  from classeviva import Utente
  today = overview.today()
  span = overview.window(today)
  if span is None:
    print("Oggi i prossimi 30 giorni escono dall'anno scolastico: l'overview non verrebbe usato. Riprova da settembre.")
    return 2
  da, a = (day.isoformat() for day in span)
  user = Utente(username, password)
  attach(user)
  timings = Timings()
  try:
    await timings.run("login (3 richieste)", user.accedi())
    agenda = await timings.run("agenda dei prossimi 30 giorni", user.agenda_da_a(da, a))
    lessons = await timings.run("registro di oggi", user.lezioni_giorno(today.isoformat()))
    raw = await timings.run("overview dei prossimi 30 giorni", user.panoramica_da_a(da, a), keep_agenda_and_lessons)
  except Exception as exc:  # il messaggio può contenere la risposta di ClasseViva: solo il tipo
    print(f"Richiesta a ClasseViva fallita: {exc.__class__.__name__}")
    return 2
  if not overview.expected(raw):
    print("L'overview non ha il formato atteso: lascia CLASSEVIVA_OVERVIEW=false.")
    return 1
  today_lessons = [item for item in raw["lessons"] if item["evtDate"] == today.isoformat()]
  same = compare(f"agenda {da} - {a}", agenda, raw["agenda"], AGENDA_FIELDS)
  same = compare(f"registro di oggi ({today.isoformat()})", lessons, today_lessons, LESSON_FIELDS) and same
  if not lessons and not today_lessons:
    print("  (oggi nessuna lezione firmata: per il registro questo confronto non dice niente, riprova un giorno di scuola)")
  if year:
    await check_year(user, today, span[1], timings)
  timings.print()
  if same:
    print("\nTutto uguale nell'overview dei prossimi 30 giorni. Se lo è anche in altri giorni, puoi attivare "
          "CLASSEVIVA_OVERVIEW=true.")
    return 0
  print("\nCi sono differenze nell'overview dei prossimi 30 giorni: lascia CLASSEVIVA_OVERVIEW=false.")
  return 1


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--username", default=os.getenv("CLASSVIVA_USERNAME"))
  p.add_argument("--year", action="store_true", help="prova anche l'overview dell'anno, con voti e assenze (3 richieste in più)")
  args = p.parse_args()
  if not args.username:
    p.error("serve --username (o CLASSVIVA_USERNAME)")
  password = os.getenv("CLASSVIVA_PASSWORD") or getpass.getpass("Password ClasseViva: ")
  return asyncio.run(check(args.username, password, args.year))


if __name__ == "__main__":
  sys.exit(main())
