import json
from datetime import date

import pytest

from scripts.bacheca_fetch import ocr_changes as oc


def ocr_result(source, data_iso="2026-11-17", titolo="alta", **sections):
  result = {"schema_versione": 2, "_source": source, "data_iso": data_iso, "titolo_affidabilita": titolo,
            "entrate": [], "uscite": [], "senza_lezioni_pomeridiane": [], "cambi_aula": []}
  result.update(sections)
  return result


ROOM_OK = {"unit_id": "r1", "classe": "4A", "orario": "10:40 - 11:30", "aula": "LAB. B201", "affidabilita": "alta",
           "motivi": [], "verifica": "ok"}
ROOM_DOUBT = {"unit_id": "r2", "classe": "4B", "orario": "08:10 - 09:00", "aula": "AULA B1", "affidabilita": "media",
              "motivi": ["aula_fuori_elenco"], "verifica": "da_verificare"}
EXIT_OK = {"unit_id": "u1", "ora": "12:35", "classi": ["4A"], "note": "", "affidabilita": "alta", "motivi": []}


def test_day_from_result_keeps_only_reliable_entries():
  day = oc.day_from_result(ocr_result("a.png", cambi_aula=[ROOM_OK, ROOM_DOUBT], uscite=[EXIT_OK]), "alta")
  assert day["data_iso"] == "2026-11-17"
  assert day["cambi_aula"] == [{"unit_id": "r1", "classe": "4A", "orario": "10:40 - 11:30", "aula": "LAB. B201", "affidabilita": "alta"}]
  assert day["uscite"][0]["classi"] == ["4A"]
  assert len(oc.day_from_result(ocr_result("a.png", cambi_aula=[ROOM_OK, ROOM_DOUBT]), "media")["cambi_aula"]) == 2


def test_day_from_result_skips_unsure_date():
  assert oc.day_from_result(ocr_result("a.png", data_iso=None), "alta") is None
  assert oc.day_from_result(ocr_result("a.png", titolo="bassa"), "alta") is None
  # titolo incerto ma data coerente con la pubblicazione della comunicazione: si usa
  assert oc.day_from_result(ocr_result("a.png", titolo="media"), "alta", "2026-11-16T14:00:00+01:00")["data_iso"] == "2026-11-17"
  # data lontana dalla pubblicazione: probabilmente letta male
  assert oc.day_from_result(ocr_result("a.png", titolo="media"), "alta", "2026-05-01T14:00:00+02:00") is None


def test_build_days_latest_publication_wins_and_past_days_are_dropped():
  first = {"data_iso": "2026-11-17", "entrate": [], "uscite": [], "senza_lezioni_pomeridiane": [], "cambi_aula": [ROOM_OK]}
  update = {"data_iso": "2026-11-17", "entrate": [], "uscite": [EXIT_OK], "senza_lezioni_pomeridiane": [], "cambi_aula": []}
  second_image = {"data_iso": "2026-11-17", "entrate": [], "uscite": [], "senza_lezioni_pomeridiane": [], "cambi_aula": [ROOM_DOUBT]}
  old = {"data_iso": "2026-11-10", "entrate": [], "uscite": [], "senza_lezioni_pomeridiane": [], "cambi_aula": [ROOM_OK]}
  days = oc.build_days(
    [("2026-11-16T12:00:00", [first]), ("2026-11-16T15:00:00", [update, second_image]), ("2026-11-09T12:00:00", [old])],
    today=date(2026, 11, 17),
  )
  assert [day["data_iso"] for day in days] == ["2026-11-17"]
  assert days[0]["uscite"] == [EXIT_OK] and days[0]["cambi_aula"] == [ROOM_DOUBT]  # l'aggiornamento sostituisce, le sue immagini si uniscono


@pytest.fixture
def board(tmp_path):
  image = tmp_path / "allegati" / "cartellone.png"
  image.parent.mkdir()
  image.write_bytes(b"png finto")
  pdf = tmp_path / "allegati" / "circolare.pdf"
  pdf.write_bytes(b"pdf")
  matches = tmp_path / "board_matches.json"
  matches.write_text(json.dumps({"matches": [{"pubDT": "2026-11-16T12:00:00", "evtCode": "CF", "pubId": 1,
                                              "downloaded_attachments": [str(image), str(pdf)]}]}))
  return tmp_path, matches


def make_args(tmp_path, matches, **extra):
  args = oc.parse_args(["--matches", str(matches), "--output", str(tmp_path / "out" / "data.json"),
                        "--cache-dir", str(tmp_path / "cache")], {})
  for key, value in extra.items():
    setattr(args, key, value)
  return args


def test_run_writes_changes_and_uses_cache(board):
  tmp_path, matches = board
  calls = []

  def fake_ocr(image):
    calls.append(image.name)
    return ocr_result(image.name, cambi_aula=[ROOM_OK, ROOM_DOUBT])

  args = make_args(tmp_path, matches)
  assert oc.run(args, fake_ocr, today=date(2026, 11, 17)) == 0
  payload = json.loads((tmp_path / "out" / "data.json").read_text(encoding="utf-8"))
  assert payload["affidabilita_minima"] == "alta"
  assert [entry["classe"] for entry in payload["giorni"][0]["cambi_aula"]] == ["4A"]
  assert calls == ["cartellone.png"]  # il PDF non va all'OCR

  assert oc.run(args, fake_ocr, today=date(2026, 11, 17)) == 0
  assert calls == ["cartellone.png"]  # seconda volta: risultato dalla cache


def test_run_keeps_previous_file_when_every_image_fails(board):
  tmp_path, matches = board
  output = tmp_path / "out" / "data.json"
  output.parent.mkdir()
  output.write_text('{"giorni": ["precedente"]}')

  def broken_ocr(image):
    raise oc.OcrError("Ollama non risponde")

  assert oc.run(make_args(tmp_path, matches), broken_ocr, today=date(2026, 11, 17)) == 1
  assert json.loads(output.read_text()) == {"giorni": ["precedente"]}


def test_run_rejects_unknown_ocr_format(board):
  tmp_path, matches = board
  assert oc.run(make_args(tmp_path, matches), lambda image: {"schema_versione": 1}, today=date(2026, 11, 17)) == 1


def test_run_reports_missing_matches_file(tmp_path):
  assert oc.run(make_args(tmp_path, tmp_path / "manca.json"), lambda image: {}, today=date(2026, 11, 17)) == 2


# ---------- servizio OCR via HTTP (container ocr, anche su un altro Raspberry) ----------
TOKEN = "t" * 40


@pytest.fixture
def ocr_server():
  """Finto servizio OCR: controlla il token e restituisce un risultato per l'immagine ricevuta."""
  import threading
  from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
  from urllib.parse import parse_qs, urlsplit

  received = []

  class Handler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
      body = self.rfile.read(int(self.headers["Content-Length"]))
      query = parse_qs(urlsplit(self.path).query)
      received.append((urlsplit(self.path).path, self.headers.get("Authorization"), query.get("nome"), body))
      if self.headers.get("Authorization") != f"Bearer {TOKEN}":
        self.send_response(401)
        self.end_headers()
        self.wfile.write(b'{"detail": "Token non valido"}')
        return
      payload = json.dumps(ocr_result(query["nome"][0], uscite=[EXIT_OK])).encode()
      self.send_response(200)
      self.send_header("Content-Type", "application/json")
      self.send_header("Content-Length", str(len(payload)))
      self.end_headers()
      self.wfile.write(payload)

    def log_message(self, *args):
      pass

  server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
  threading.Thread(target=server.serve_forever, daemon=True).start()
  yield f"http://127.0.0.1:{server.server_port}", received
  server.shutdown()


def test_run_uses_the_ocr_service_when_ocr_url_is_set(board, ocr_server):
  tmp_path, matches = board
  url, received = ocr_server
  args = oc.parse_args(["--matches", str(matches), "--output", str(tmp_path / "out" / "data.json"),
                        "--cache-dir", str(tmp_path / "cache")], {"OCR_URL": url + "/", "OCR_TOKEN": TOKEN})
  assert oc.run(args, today=date(2026, 11, 17)) == 0
  assert received == [("/ocr", f"Bearer {TOKEN}", ["cartellone.png"], b"png finto")]
  payload = json.loads((tmp_path / "out" / "data.json").read_text(encoding="utf-8"))
  assert payload["giorni"][0]["uscite"][0]["classi"] == ["4A"]


def test_http_runner_errors(tmp_path, ocr_server):
  url, _ = ocr_server
  image = tmp_path / "a.png"
  image.write_bytes(b"x")
  with pytest.raises(oc.OcrError, match="401"):
    oc.http_runner(url, "s" * 40, 5)(image)
  with pytest.raises(oc.OcrError, match="non raggiungibile"):
    oc.http_runner("http://127.0.0.1:1", TOKEN, 5)(image)
  with pytest.raises(oc.OcrError, match="OCR_TOKEN"):
    oc.http_runner(url, "corto", 5)
  with pytest.raises(oc.OcrError, match="OCR_URL"):
    oc.http_runner("ftp://ocr", TOKEN, 5)


def test_missing_token_with_ocr_url_stops_the_run(board):
  tmp_path, matches = board
  args = oc.parse_args(["--matches", str(matches), "--cache-dir", str(tmp_path / "cache"),
                        "--output", str(tmp_path / "data.json")], {"OCR_URL": "http://ocr:8090"})
  assert oc.run(args, today=date(2026, 11, 17)) == 2


def test_run_writes_a_report_with_what_is_shown_and_why_not(board):
  tmp_path, matches = board
  oc.run(make_args(tmp_path, matches), lambda image: ocr_result(image.name, cambi_aula=[ROOM_OK, ROOM_DOUBT]),
         today=date(2026, 11, 17))
  report = json.loads((tmp_path / "out" / "ocr-report.json").read_text(encoding="utf-8"))
  assert report["affidabilita_minima"] == "alta" and report["esito"] == "1 giorni salvati, 0 immagini non lette"
  assert report["riepilogo"] == {"comunicazioni": 1, "immagini": 1, "immagini_con_errore": 0, "immagini_ignorate": 0,
                                 "voci_lette": 2, "voci_mostrate": 1, "voci_sotto_la_soglia": 1}
  image = report["comunicazioni"][0]["immagini"][0]
  assert image["file"] == "cartellone.png" and image["stato"] == "letta" and image["mostrata"] is True
  shown, doubtful = image["voci"]["cambi_aula"]
  assert shown["mostrata"] and not doubtful["mostrata"] and not doubtful["sopra_la_soglia"]
  assert doubtful["motivi"] == ["aula_fuori_elenco"]  # la lettura completa, per capire perché è "media"
  assert image["lettura"]["data_iso"] == "2026-11-17" and "cambi_aula" not in image["lettura"]


def test_report_lists_errors_and_superseded_or_past_images(board):
  tmp_path, matches = board

  def broken(image):
    raise oc.OcrError("Servizio OCR non raggiungibile")

  assert oc.run(make_args(tmp_path, matches), broken, today=date(2026, 11, 17)) == 1
  report = json.loads((tmp_path / "out" / "ocr-report.json").read_text(encoding="utf-8"))
  assert report["esito"].startswith("nessuna immagine letta")
  assert report["comunicazioni"][0]["immagini"][0] == {"file": "cartellone.png", "stato": "errore",
                                                        "errore": "Servizio OCR non raggiungibile", "mostrata": False}

  first, update, past = ({"pubDT": published} for published in ("2026-11-16T12:00:00", "2026-11-16T15:00:00", "2026-11-09T12:00:00"))
  report = []
  for index, match in enumerate((first, update, past)):
    image = tmp_path / f"{index}.png"
    image.write_bytes(str(index).encode())  # contenuti diversi: la cache dell'OCR va per contenuto
    match["downloaded_attachments"] = [str(image)]
  publications, _ = oc.collect([first, update, past], lambda image: ocr_result(image.name, data_iso=None),
                               tmp_path / "cache2", "alta", report)
  assert [entry["immagini"][0]["motivo"] for entry in report] == ["data del cartellone non letta"] * 3

  report = []
  dates = iter(["2026-11-17", "2026-11-17", "2026-11-10"])
  publications, _ = oc.collect([first, update, past], lambda image: ocr_result(image.name, data_iso=next(dates), uscite=[EXIT_OK]),
                               tmp_path / "cache3", "alta", report)
  oc.mark_shown(report, publications, date(2026, 11, 17))
  notes = [(entry["immagini"][0]["mostrata"], entry["immagini"][0].get("nota")) for entry in report]
  assert notes == [(False, "sostituita da una comunicazione più recente per lo stesso giorno"), (True, None),
                   (False, "giorno già passato")]
