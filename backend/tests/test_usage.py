"""Statistiche d'uso: nuovi, ricorrenti, collegati, e GET /internal/stats nascosto a chi non deve vederlo."""
import time
from datetime import date, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import classeviva, db as appdb, usage
from app.config import Settings
from app.db import Base, UsageDay, UsageUser, make_engine
from conftest import login

TOKEN = "t" * 40
STATS = {"Authorization": f"Bearer {TOKEN}"}
DAY = date(2026, 12, 9)


@pytest.fixture
def engine(tmp_path, monkeypatch):
  eng = make_engine(f"sqlite:///{tmp_path / 'usage.db'}")
  Base.metadata.create_all(eng)
  monkeypatch.setattr(appdb, "get_engine", lambda: eng)
  import app.main as main
  monkeypatch.setattr(main, "get_engine", lambda: eng)
  yield eng
  eng.dispose()


@pytest.fixture
def usage_on(engine, settings, monkeypatch):
  monkeypatch.setattr(settings, "stats_token", TOKEN)
  monkeypatch.setattr(settings, "database_url", "sqlite://")
  monkeypatch.setattr(usage, "today", lambda: DAY)
  usage.tracker.clear()
  yield
  usage.tracker.clear()


def stats(client, headers=STATS):
  return client.get("/internal/stats", headers=headers)


def users(engine):
  with Session(engine) as db:
    return [(u.user_hash, u.first_seen, u.last_seen) for u in db.scalars(select(UsageUser))]


def test_disabled_without_token(client):
  assert not Settings(_env_file=None, database_url="sqlite://").usage_enabled
  assert not Settings(_env_file=None, stats_token=TOKEN).usage_enabled
  assert stats(client).status_code == 404


def test_short_token_rejected_in_production():
  base = {"environment": "production", "jwt_secret": "x" * 40, "schedule_source": "db", "database_url": "sqlite://",
          "cors_origins": "https://a.example", "allowed_hosts": "api.example"}
  Settings(_env_file=None, **base, stats_token=TOKEN)
  with pytest.raises(ValueError, match="STATS_TOKEN"):
    Settings(_env_file=None, **base, stats_token="corto")


@pytest.mark.parametrize("headers", [
  {},  # senza token
  {"Authorization": "Bearer sbagliato"},
  {**STATS, "X-Forwarded-For": "1.2.3.4"},  # arrivata da Caddy
  {**STATS, "CF-Connecting-IP": "1.2.3.4"},  # arrivata dal tunnel di Cloudflare
])
def test_hidden_unless_local_with_token(usage_on, client, headers):
  r = stats(client, headers)
  assert r.status_code == 404 and r.json()["code"] == "not_found"


def test_first_login_then_returning_next_day(usage_on, client, engine, monkeypatch):
  auth = login(client)
  client.get("/auth/me", headers=auth)
  body = stats(client).json()
  assert body["oggi"] == {"data": "2026-12-09", "nuovi": 1, "ricorrenti": 0}
  assert body["online"] == {"5m": 1, "15m": 1, "60m": 1}
  assert body["sessioni_aperte"] == 1 and body["utenti_totali"] == 1 and body["attivi_7g"] == 1
  assert len(body["giorni"]) == usage.HISTORY_DAYS and body["giorni"][-1] == body["oggi"]

  login(client)  # stesso giorno, altro dispositivo: sempre un utente solo
  assert stats(client).json()["oggi"] == {"data": "2026-12-09", "nuovi": 1, "ricorrenti": 0}

  tomorrow = DAY + timedelta(days=1)
  monkeypatch.setattr(usage, "today", lambda: tomorrow)
  client.get("/auth/me", headers=auth)
  body = stats(client).json()
  assert body["oggi"] == {"data": "2026-12-10", "nuovi": 0, "ricorrenti": 1}
  assert body["giorni"][-2] == {"data": "2026-12-09", "nuovi": 1, "ricorrenti": 0}
  assert body["utenti_totali"] == 1 and body["dal"] == "2026-12-09"


def test_database_holds_no_username(usage_on, client, engine):
  login(client, "S123X")
  login(client, "s123x")  # maiuscole e minuscole: stesso utente
  stats(client)
  [(user_hash, first, last)] = users(engine)
  assert "123" not in user_hash and len(user_hash) == 64 and first == last == DAY
  assert user_hash != classeviva.pseudonym("S123X")  # non si collega ai log


def test_online_counts_only_recent_requests(usage_on, client):
  login(client, "S1X")
  login(client, "S2X")
  for s in classeviva.store._sessions.values():
    if s.username == "S2X":
      s.last_used = time.monotonic() - 20 * 60  # ultima richiesta 20 minuti fa
  body = stats(client).json()
  assert body["online"] == {"5m": 1, "15m": 1, "60m": 2}
  assert body["utenti_con_sessione"] == 2


def test_inactive_pseudonyms_are_deleted(usage_on, client, engine, settings):
  old = DAY - timedelta(days=settings.usage_retention_days + 1)
  with Session(engine) as db, db.begin():
    db.add(UsageUser(user_hash="a" * 64, first_seen=old, last_seen=old))
    db.add(UsageUser(user_hash="b" * 64, first_seen=old, last_seen=DAY - timedelta(days=3)))
    db.add(UsageDay(day=old, new_users=2, returning_users=0))
  body = stats(client).json()
  assert [u[0] for u in users(engine)] == ["b" * 64]
  assert body["utenti_totali"] == 1 and body["attivi_7g"] == 1 and body["attivi_30g"] == 1
  assert body["dal"] == old.isoformat()  # i totali dei giorni sono solo numeri: restano


def test_seen_users_survive_a_database_error(usage_on, client, monkeypatch):
  login(client)

  def broken():
    raise RuntimeError("database giù")
  real = appdb.get_engine
  monkeypatch.setattr(appdb, "get_engine", broken)
  with pytest.raises(RuntimeError):
    usage.tracker.flush(DAY)
  monkeypatch.setattr(appdb, "get_engine", real)
  assert stats(client).json()["oggi"]["nuovi"] == 1
