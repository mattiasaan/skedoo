"""Esegue periodicamente il fetch della bacheca ClasseViva.

Avvio dalla directory ``backend``:

    python -m scripts.bacheca_fetch.run_periodic

Ogni ciclo: scarica la bacheca (fetch_bacheca) e, se va a buon fine, legge con l'OCR le immagini
dei cartelloni e aggiorna data/dati-bacheca/data.json (ocr_changes).

Configurazione tramite ambiente/.env:
``CLASSVIVA_USERNAME``, ``CLASSVIVA_PASSWORD``,
``BACHECA_FETCH_INTERVAL_SECONDS`` (default 900), ``BACHECA_OCR_ENABLED`` (default true) e la fascia oraria in cui
si chiama ClasseViva, ``BACHECA_FETCH_START`` / ``BACHECA_FETCH_END`` (default 06:30 e 21:00, ora di ``TIMEZONE``);
per l'OCR vedi le variabili in ocr_changes.py.
"""
from __future__ import annotations

import asyncio
import logging
import os
import signal
from datetime import datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import fetch_bacheca, ocr_changes

BACKEND_DIR = Path(__file__).resolve().parents[2]
DEFAULT_OUTPUT = BACKEND_DIR / "data" / "bacheca_fetch" / "board_matches.json"
DEFAULT_ATTACHMENTS = BACKEND_DIR / "data" / "bacheca_fetch" / "attachments"

log = logging.getLogger("skedoo.bacheca_fetch")


def _positive_seconds(name: str, default: int) -> int:
  raw = os.getenv(name)
  if raw is None:
    return default
  try:
    value = int(raw)
  except ValueError as exc:
    raise ValueError(f"{name} deve essere un numero intero") from exc
  if value < 1:
    raise ValueError(f"{name} deve essere maggiore di zero")
  return value


def _clock(name: str, default: str) -> time:
  raw = os.getenv(name, default).strip()
  try:
    hours, minutes = raw.split(":")
    return time(int(hours), int(minutes))
  except ValueError as exc:
    raise ValueError(f"{name} deve essere un orario HH:MM") from exc


def active(now: time, start: time, end: time) -> bool:
  """Dentro la fascia [start, end). start == end: sempre; start > end: la fascia passa la mezzanotte."""
  if start == end:
    return True
  if start < end:
    return start <= now < end
  return now >= start or now < end


def _now() -> time:
  return datetime.now(ZoneInfo(os.getenv("TIMEZONE", "Europe/Rome"))).time()


def _stop_event() -> asyncio.Event:
  event = asyncio.Event()
  loop = asyncio.get_running_loop()

  def stop() -> None:
    log.info("Arresto richiesto")
    loop.call_soon_threadsafe(event.set)

  for signum in (signal.SIGINT, signal.SIGTERM):
    try:
      loop.add_signal_handler(signum, stop)
    except (NotImplementedError, RuntimeError):
      # Windows e alcuni event loop non espongono signal handler asincroni.
      signal.signal(signum, lambda *_: event.set())
  return event


def _enabled(name: str, default: str = "true") -> bool:
  return os.getenv(name, default).lower() not in {"0", "false", "no"}


def _fetch_args() -> list[str]:
  output = Path(os.getenv("CLASSVIVA_BOARD_OUTPUT", str(DEFAULT_OUTPUT)))
  attachments = Path(os.getenv("CLASSVIVA_BOARD_ATTACHMENTS", str(DEFAULT_ATTACHMENTS)))
  return ["--output", str(output), "--attachments-dir", str(attachments)]


async def cycle(args: list[str], with_ocr: bool) -> None:
  """Un giro completo. Un errore imprevisto viene registrato ma non ferma il servizio: si riprova al giro dopo."""
  try:
    await _cycle(args, with_ocr)
  except Exception:  # noqa: BLE001 - un processo periodico non deve morire per un errore di un singolo giro
    log.exception("Errore inatteso durante l'aggiornamento della bacheca; riprovo al prossimo ciclo")


async def _cycle(args: list[str], with_ocr: bool) -> None:
  """Fetch della bacheca e, se riuscito, OCR dei cartelloni."""
  result = await fetch_bacheca.main(args)
  if result:
    log.error("Fetch fallito con codice %s; riprovo al prossimo ciclo", result)
    return
  if with_ocr:
    matches = args[args.index("--output") + 1]
    # l'OCR è lento (minuti per immagine) e sincrono: gira in un thread per non bloccare l'arresto
    code = await asyncio.to_thread(ocr_changes.main, ["--matches", matches])
    if code:
      log.error("Aggiornamento delle variazioni terminato con codice %s", code)


class Window:
  """Fascia oraria in cui il worker chiama ClasseViva: fuori nessuna richiesta (di notte le comunicazioni sono rare,
  e ogni giro è un accesso in più dall'IP del server). Le comunicazioni pubblicate di notte arrivano al primo giro
  della mattina."""

  def __init__(self, start: time, end: time):
    self.start, self.end = start, end
    self.paused = False

  def allows(self, now: time) -> bool:
    if active(now, self.start, self.end):
      if self.paused:
        log.info("Dentro la fascia %s-%s: riprendo a leggere la bacheca", self._fmt(self.start), self._fmt(self.end))
      self.paused = False
      return True
    if not self.paused:
      log.info("Fuori dalla fascia %s-%s: nessuna richiesta a ClasseViva fino alle %s",
               self._fmt(self.start), self._fmt(self.end), self._fmt(self.start))
      fetch_bacheca.forget_session()  # domattina un login nuovo
    self.paused = True
    return False

  @staticmethod
  def _fmt(value: time) -> str:
    return value.strftime("%H:%M")


async def scheduled_cycle(args: list[str], with_ocr: bool, window: Window) -> None:
  if window.allows(_now()):
    await cycle(args, with_ocr)


async def run() -> None:
  interval = _positive_seconds("BACHECA_FETCH_INTERVAL_SECONDS", 15 * 60)
  window = Window(_clock("BACHECA_FETCH_START", "06:30"), _clock("BACHECA_FETCH_END", "21:00"))
  stop = _stop_event()
  args = _fetch_args()
  with_ocr = _enabled("BACHECA_OCR_ENABLED")

  if _enabled("BACHECA_FETCH_RUN_ON_START"):
    await scheduled_cycle(args, with_ocr, window)

  while True:
    try:
      await asyncio.wait_for(stop.wait(), timeout=interval)
      return
    except asyncio.TimeoutError:
      await scheduled_cycle(args, with_ocr, window)


def main() -> int:
  logging.basicConfig(
    level=os.getenv("BACHECA_FETCH_LOG_LEVEL", "INFO").upper(),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
  )
  try:
    asyncio.run(run())
  except ValueError as exc:
    log.error("%s", exc)
    return 2
  except KeyboardInterrupt:
    return 0
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
