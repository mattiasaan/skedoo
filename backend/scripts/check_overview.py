"""Confronta l'overview di ClasseViva con l'agenda e il registro di oggi, con un account vero.

Serve prima di attivare CLASSEVIVA_OVERVIEW=true (app/overview.py): l'overview dei prossimi 30 giorni deve contenere
esattamente le stesse voci dell'agenda (agendav2) e lo stesso registro di oggi, con gli stessi valori nei campi che
Skedoo usa. Stampa solo conteggi, id e nomi dei campi diversi, mai il contenuto (compiti, docenti, argomenti).

Dalla cartella backend:

    python -m scripts.check_overview --username S1234567X

La password si chiede a terminale (oppure CLASSVIVA_PASSWORD). Fa 6 richieste a ClasseViva: login (3), agenda,
registro di oggi e overview. Conviene provarlo più di una volta, in giorni di scuola con compiti e verifiche in
agenda e nel pomeriggio, quando il registro di oggi è già firmato.
"""
import argparse
import asyncio
import getpass
import os
import sys

from app import overview
from app.upstream import attach

# i campi che leggono app/agenda.py e app/lessons.py
AGENDA_FIELDS = ("evtCode", "evtDatetimeBegin", "evtDatetimeEnd", "isFullDay", "subjectDesc", "authorName", "notes")
LESSON_FIELDS = ("evtDate", "evtCode", "evtHPos", "evtDuration", "subjectDesc", "authorName", "lessonType", "lessonArg")


def compare(name: str, usual: list, from_overview: list, fields: tuple[str, ...]) -> bool:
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
  print(f"{name}: {len(a)} voci con la richiesta di sempre, {len(b)} nell'overview")
  if missing:
    print(f"  mancano nell'overview: {len(missing)} (id {', '.join(map(str, missing[:10]))})")
  if extra:
    print(f"  solo nell'overview: {len(extra)} (id {', '.join(map(str, extra[:10]))})")
  for field, count in sorted(different.items()):
    print(f"  campo {field} diverso in {count} voci")
  same = not (missing or extra or different)
  print("  uguali" if same else "  DIVERSE")
  return same


async def check(username: str, password: str) -> int:
  from classeviva import Utente
  today = overview.today()
  span = overview.window(today)
  if span is None:
    print("Oggi i prossimi 30 giorni escono dall'anno scolastico: l'overview non verrebbe usato. Riprova da settembre.")
    return 2
  da, a = (day.isoformat() for day in span)
  user = Utente(username, password)
  attach(user)
  try:
    await user.accedi()
    agenda = await user.agenda_da_a(da, a)
    lessons = await user.lezioni_giorno(today.isoformat())
    raw = await user.panoramica_da_a(da, a)
  except Exception as exc:  # il messaggio può contenere la risposta di ClasseViva: solo il tipo
    print(f"Richiesta a ClasseViva fallita: {exc.__class__.__name__}")
    return 2
  if not overview.expected(raw):
    print("L'overview non ha il formato atteso: lascia CLASSEVIVA_OVERVIEW=false.")
    return 1
  today_lessons = [item for item in raw["lessons"] if item["evtDate"] == today.isoformat()]
  same = compare(f"agenda {da} - {a}", agenda, raw["agenda"], AGENDA_FIELDS)
  same = compare(f"registro di oggi ({today.isoformat()})", lessons, today_lessons, LESSON_FIELDS) and same
  if same:
    print("\nTutto uguale. Se lo è anche in altri giorni, puoi attivare CLASSEVIVA_OVERVIEW=true.")
    return 0
  print("\nCi sono differenze: lascia CLASSEVIVA_OVERVIEW=false.")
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
