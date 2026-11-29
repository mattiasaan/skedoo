"""Confronta l'overview di ClasseViva con le richieste di sempre, con un account vero.

Serve prima di attivare CLASSEVIVA_OVERVIEW=true (app/overview.py). L'overview della finestra (dagli ultimi 30 giorni
ai prossimi 30) deve contenere, con gli stessi valori nei campi che Skedoo usa:
- le stesse voci dell'agenda (agendav2) per i prossimi 30 giorni e per gli ultimi 30;
- lo stesso registro di oggi;
- gli stessi voti e le stesse assenze, tra quelli dell'anno, con la data nella finestra.
Controlla anche la richiesta delle assenze per intervallo (`assenze_da_a`), che Profilo e Home usano per gli ultimi 30
giorni quando l'overview è spento: deve dare le stesse assenze di quelle dell'anno con la data in quei giorni.
Per filtrare usa le stesse funzioni dell'app. Stampa solo conteggi, id e nomi dei campi diversi, mai il contenuto
(compiti, docenti, argomenti); di voti e assenze nemmeno quanti sono, solo le voci che mancano e i campi diversi.

Dalla cartella backend:

    python -m scripts.check_overview --username S1234567X

La password si chiede a terminale (oppure CLASSVIVA_PASSWORD). Fa 10 richieste a ClasseViva: login (3), agenda dei
prossimi e degli ultimi 30 giorni, registro di oggi, voti, assenze dell'anno e degli ultimi 30 giorni, overview. Conviene provarlo più di una volta, in
giorni di scuola con compiti e verifiche in agenda e nel pomeriggio, quando il registro di oggi è già firmato.
"""
import argparse
import asyncio
import getpass
import json
import os
import sys
import time
from datetime import timedelta

from app import overview
from app.classeviva import without_absence_reasons
from app.upstream import attach

# i campi che leggono app/agenda.py, app/lessons.py e app/absences.py (i voti: overview.GRADE_FIELDS)
AGENDA_FIELDS = ("evtCode", "evtDatetimeBegin", "evtDatetimeEnd", "isFullDay", "subjectDesc", "authorName", "notes")
LESSON_FIELDS = ("evtDate", "evtCode", "evtHPos", "evtDuration", "subjectDesc", "authorName", "lessonType", "lessonArg")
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


async def check(username: str, password: str) -> int:
  from classeviva import Utente
  today = overview.today()
  span = overview.window(today)
  if span is None:
    print("Oggi la finestra esce dall'anno scolastico: l'overview non verrebbe usato. Riprova da settembre.")
    return 2
  upcoming = (today, today + timedelta(days=overview.WINDOW_DAYS - 1))  # la Home, Compiti, la pagina della materia
  past = (span[0], today - timedelta(days=1)) if span[0] < today else None  # l'agenda dei giorni passati
  school_year = f"{(today.year if today.month >= 9 else today.year - 1) % 100:02d}"
  user = Utente(username, password)
  attach(user)
  timings = Timings()
  try:
    await timings.run("login (3 richieste)", user.accedi())
    agenda = await timings.run("agenda dei prossimi 30 giorni", user.agenda_da_a(*(d.isoformat() for d in upcoming)))
    agenda_past = (await timings.run("agenda dei giorni passati", user.agenda_da_a(*(d.isoformat() for d in past)))
                   if past else [])
    lessons = await timings.run("registro di oggi", user.lezioni_giorno(today.isoformat()))
    grades = await timings.run("voti dell'anno", user.voti(school_year))
    absences = await timings.run("assenze dell'anno", user.assenze(), without_absence_reasons)
    recent = (span[0], today)  # = recentRange del frontend
    recent_absences = await timings.run("assenze degli ultimi 30 giorni",
                                        user.assenze_da_a(*(d.isoformat() for d in recent)), without_absence_reasons)
    raw = overview.keep(await timings.run("overview della finestra", user.panoramica_da_a(*overview.args(span)),
                                          overview.keep))
  except Exception as exc:  # il messaggio può contenere la risposta di ClasseViva: solo il tipo
    print(f"Richiesta a ClasseViva fallita: {exc.__class__.__name__}")
    return 2
  print(f"Finestra dell'overview: {span[0].isoformat()} - {span[1].isoformat()}\n")
  if not overview.expected(raw):
    print("L'overview non ha il formato atteso: lascia CLASSEVIVA_OVERVIEW=false.")
    return 1

  results = [compare("agenda dei prossimi 30 giorni", agenda, overview.agenda_between(raw["agenda"], *upcoming),
                     AGENDA_FIELDS)]
  if past:
    results.append(compare("agenda dei giorni passati", agenda_past, overview.agenda_between(raw["agenda"], *past),
                           AGENDA_FIELDS))
  today_lessons = overview.dated_between(raw["lessons"], today, today)
  results.append(compare(f"registro di oggi ({today.isoformat()})", lessons, today_lessons, LESSON_FIELDS))
  if not lessons and not today_lessons:
    print("  (oggi nessuna lezione firmata: per il registro questo confronto non dice niente, riprova un giorno di scuola)")
  for name, usual, key, fields in (("voti della finestra", grades, "grades", overview.GRADE_FIELDS),
                                   ("assenze della finestra", absences, "events", ABSENCE_FIELDS)):
    if not isinstance(raw.get(key), list):
      print(f"{name}: l'overview non li contiene")
      results.append(False)
      continue
    results.append(compare(name, overview.dated_between(usual, *span), raw[key], fields, totals=False))
  print("  (il peso dei voti, weightFactor, non si confronta: l'overview lo scrive diverso e al Galilei non conta)")
  print("\nSenza overview:")
  range_ok = compare("assenze degli ultimi 30 giorni, richiesta per intervallo",
                     overview.dated_between(absences, *recent), recent_absences, ABSENCE_FIELDS, totals=False)
  timings.print()

  if not range_ok:
    print("\nATTENZIONE: le assenze per intervallo sono diverse da quelle dell'anno. Profilo e Home le usano anche con "
          "l'overview spento: va sistemato.")
  if all(results):
    print("\nTutto uguale nell'overview. Se lo è anche in altri giorni, puoi attivare CLASSEVIVA_OVERVIEW=true.")
    return 0 if range_ok else 1
  print("\nCi sono differenze nell'overview: lascia CLASSEVIVA_OVERVIEW=false.")
  return 1


def main() -> int:
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("--username", default=os.getenv("CLASSVIVA_USERNAME"))
  args = p.parse_args()
  if not args.username:
    p.error("serve --username (o CLASSVIVA_USERNAME)")
  password = os.getenv("CLASSVIVA_PASSWORD") or getpass.getpass("Password ClasseViva: ")
  return asyncio.run(check(args.username, password))


if __name__ == "__main__":
  sys.exit(main())
