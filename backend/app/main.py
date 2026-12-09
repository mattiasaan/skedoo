import asyncio
import inspect
import logging
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agenda, auth, grades, schedules, absences, board, debug, didactics, changes, lessons, push, push_sender, upstream, usage
from .classeviva import store
from .config import get_settings
from .db import Base, get_engine
from .errors import AppError, error_response, register_error_handlers
from .security import client_ip, rate_limit

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
settings = get_settings()

MAX_BODY_BYTES = 16 * 1024  # le richieste sono piccole (il login pesa poche decine di byte)
JANITOR_SECONDS = 30  # ogni quanto si tolgono dalla memoria sessioni scadute e risposte di ClasseViva vecchie
STATS_SECONDS = 5 * 60  # ogni quanto si scrive nel log la riga con le richieste a ClasseViva (app/upstream.py)
SECURITY_HEADERS = {
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
  "Referrer-Policy": "no-referrer",
  "Cache-Control": "no-store",  # dati personali: mai in cache condivise (gli endpoint possono sovrascrivere)
}


async def every(seconds: float, job, name: str) -> None:
  """`job` ogni `seconds` finché l'API è accesa. Un errore finisce nel log e al giro dopo si riprova: un compito di
  servizio che muore in silenzio (es. la pulizia della memoria) si noterebbe solo dopo giorni."""
  while True:
    await asyncio.sleep(seconds)
    try:
      result = job()
      if inspect.isawaitable(result):
        await result
    except Exception:  # noqa: BLE001 - vedi sopra
      logging.getLogger("skedoo").exception("%s non riuscito: riprovo tra %d s", name, seconds)


@asynccontextmanager
async def lifespan(_: FastAPI):
  if settings.schedule_source == "db" or settings.push_enabled or settings.usage_enabled:  # tabelle nel database
    with Session(get_engine()) as db:  # se il database non risponde meglio fallire subito che a ogni richiesta
      db.execute(select(1))
    Base.metadata.create_all(get_engine())  # crea solo le tabelle che mancano (vuote finché non importi gli orari)
  tasks = [
    # le durate promesse dall'informativa (sessioni, cache delle risposte) valgono anche quando nessuno usa l'app
    asyncio.create_task(every(JANITOR_SECONDS, store.prune, "Pulizia di sessioni e cache")),
    # una riga di log con richieste a ClasseViva, login, errori, pause (serve a tarare i limiti)
    asyncio.create_task(every(STATS_SECONDS, upstream.log_stats, "Contatori di ClasseViva")),
  ]
  if settings.push_enabled:
    tasks.append(asyncio.create_task(push_sender.run_forever()))
  if settings.usage_enabled:  # in un thread: se il database è lento non ferma le richieste
    tasks.append(asyncio.create_task(every(usage.FLUSH_SECONDS, lambda: asyncio.to_thread(usage.tracker.flush),
                                           "Statistiche d'uso")))
  try:
    yield
  finally:
    for task in tasks:
      task.cancel()
      with suppress(asyncio.CancelledError):
        await task
    if settings.usage_enabled:  # all'arresto (es. un deploy) non si perde l'ultimo minuto
      try:
        await asyncio.to_thread(usage.tracker.flush)
      except Exception:  # noqa: BLE001 - l'arresto deve finire comunque
        logging.getLogger("skedoo").exception("Statistiche d'uso non salvate all'arresto")


app = FastAPI(
  title="Skedoo API", version="0.3.0", lifespan=lifespan,
  docs_url=None if settings.is_production else "/docs",  # in produzione la documentazione è spenta
  redoc_url=None, openapi_url=None if settings.is_production else "/openapi.json",
)


@app.middleware("http")
async def protect(request: Request, call_next):
  """Per ogni richiesta: rate limit per IP, limite alla dimensione del body, header di sicurezza."""
  try:
    rate_limit(f"ip:{client_ip(request)}", settings.rate_limit_ip)
    length = request.headers.get("content-length")
    if "transfer-encoding" in request.headers or (length and (not length.isdigit() or int(length) > MAX_BODY_BYTES)):
      raise AppError(413, "payload_too_large", "Richiesta troppo grande")
  except AppError as e:
    response = error_response(e.status, e.code, e.message, e.headers)
  else:
    response = await call_next(request)
  for name, value in SECURITY_HEADERS.items():
    response.headers.setdefault(name, value)
  if settings.is_production:
    response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    # l'API restituisce solo JSON (in sviluppo /docs ha bisogno di script e stili esterni)
    response.headers.setdefault("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
  return response


# L'ultimo middleware aggiunto è il più esterno: CORS avvolge tutto, così anche gli errori 413/429 hanno gli header CORS
app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.hosts)
app.add_middleware(
  CORSMiddleware, allow_origins=settings.origins, allow_methods=["GET", "POST"],
  allow_headers=["Authorization", "Content-Type"], expose_headers=["Retry-After", "Content-Disposition"],  # il nome dei file scaricati
  # ogni richiesta con il token fa partire prima un OPTIONS: il browser se lo ricorda fino a 2 ore (Chrome non va oltre)
  max_age=7200,
)
register_error_handlers(app)

for module in (auth, schedules, grades, agenda, absences, board, didactics, changes, lessons, push, debug, usage):
  app.include_router(module.router)


@app.get("/health", tags=["Health"])
def health():
  return {"status": "ok"}
