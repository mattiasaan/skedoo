#!/usr/bin/env python3
"""Mini dashboard delle statistiche d'uso di Skedoo: utenti nuovi, ricorrenti e collegati adesso.

Gira sul Pi del backend, fuori da Docker, solo con la libreria standard di Python. Legge GET /internal/stats dall'API
su 127.0.0.1:API_PORT con STATS_TOKEN (da deploy/.env) e ascolta SOLO su 127.0.0.1: a pubblicarla nella tailnet ci
pensa `tailscale serve` (deploy/stats/README.md). Da internet non è raggiungibile.

  python3 dashboard.py              dashboard su http://127.0.0.1:8787
  python3 dashboard.py --once       stampa i numeri ed esce
  python3 dashboard.py --port 9000  altra porta
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
TIMEOUT = 10


def read_env(path: Path) -> dict:
  env = {}
  if not path.is_file():
    return env
  for line in path.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line and not line.startswith("#") and "=" in line:
      key, value = line.split("=", 1)
      env[key.strip()] = value.strip().strip("'\"")
  return env


class Api:
  def __init__(self, env_file: Path):
    env = read_env(env_file)
    self.token = env.get("STATS_TOKEN", "")
    if not self.token:
      sys.exit(f"STATS_TOKEN mancante in {env_file}: esegui deploy/init-env.sh e riavvia l'API (README).")
    port = env.get("API_PORT") or "8000"
    self.url = f"http://127.0.0.1:{port}/internal/stats"
    hosts = [h.strip() for h in (env.get("ALLOWED_HOSTS") or env.get("API_DOMAIN") or "localhost").split(",")]
    self.host = next((h for h in hosts if h), "localhost")  # l'API accetta solo i suoi domini (ALLOWED_HOSTS)

  def stats(self) -> dict:
    request = urllib.request.Request(self.url, headers={"Authorization": f"Bearer {self.token}", "Host": self.host})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
      return json.load(response)


def summary(s: dict) -> str:
  o, oggi = s["online"], s["oggi"]
  return "\n".join([
    f"Skedoo, {s['generato'][:16].replace('T', ' ')}",
    f"  collegati adesso   {o['5m']}   (15 min: {o['15m']}, 1 ora: {o['60m']})",
    f"  oggi               {oggi['nuovi']} nuovi, {oggi['ricorrenti']} ricorrenti",
    f"  attivi             {s['attivi_7g']} negli ultimi 7 giorni, {s['attivi_30g']} negli ultimi 30",
    f"  utenti totali      {s['utenti_totali']}   (dati dal {s['dal'] or '-'})",
    f"  sessioni aperte    {s['sessioni_aperte']}   ({s['utenti_con_sessione']} utenti)",
  ])


def handler_for(api: Api):
  class Handler(BaseHTTPRequestHandler):
    server_version = "skedoo-stats"
    sys_version = ""

    def _send(self, status: int, body: bytes, content_type: str) -> None:
      self.send_response(status)
      self.send_header("Content-Type", content_type)
      self.send_header("Content-Length", str(len(body)))
      self.send_header("Cache-Control", "no-store")
      self.send_header("X-Content-Type-Options", "nosniff")
      self.send_header("Referrer-Policy", "no-referrer")
      self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                       "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
      self.end_headers()
      self.wfile.write(body)

    def do_GET(self):  # noqa: N802 - nome imposto da http.server
      path = self.path.split("?", 1)[0]
      if path in ("/", "/index.html"):
        self._send(200, PAGE.encode(), "text/html; charset=utf-8")
      elif path == "/data":
        try:
          body, status = json.dumps(api.stats()).encode(), 200
        except urllib.error.HTTPError as e:
          hint = " (STATS_TOKEN diverso da quello dell'API? Riavviala dopo averlo impostato)" if e.code == 404 else ""
          body, status = json.dumps({"errore": f"L'API ha risposto {e.code}{hint}"}).encode(), 502
        except (urllib.error.URLError, OSError, ValueError) as e:
          body, status = json.dumps({"errore": f"API non raggiungibile: {e}"}).encode(), 502
        self._send(status, body, "application/json")
      else:
        self._send(404, b"not found", "text/plain")

    def log_message(self, *_):  # niente log delle richieste
      pass

  return Handler


def main() -> None:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--port", type=int, default=8787)
  parser.add_argument("--env", type=Path, default=ENV_FILE, help="file .env del deploy (default: deploy/.env)")
  parser.add_argument("--once", action="store_true", help="stampa i numeri ed esce")
  args = parser.parse_args()
  api = Api(args.env)
  if args.once:
    try:
      print(summary(api.stats()))
    except (urllib.error.URLError, OSError) as e:
      sys.exit(f"API non raggiungibile ({api.url}): {e}")
    return
  server = ThreadingHTTPServer(("127.0.0.1", args.port), handler_for(api))
  print(f"Dashboard su http://127.0.0.1:{args.port} (per la tailnet: sudo tailscale serve --bg {args.port})", flush=True)
  try:
    server.serve_forever()
  except KeyboardInterrupt:
    pass


PAGE = r"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Skedoo · utenti</title>
<style>
  :root {
    color-scheme: light;
    --surface-0: #f6f6f4; --surface-1: #ffffff; --border: #e4e4e0;
    --text-primary: #191919; --text-secondary: #666666; --grid: #ececea;
    --series-1: #257de0; --series-2: #f47230; --danger: #c62828;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      color-scheme: dark;
      --surface-0: #111111; --surface-1: #191919; --border: #2c2c2c;
      --text-primary: #efefef; --text-secondary: #9c9c9c; --grid: #262626;
      --series-1: #338ced; --series-2: #e76624; --danger: #ef6c6c;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--surface-0); color: var(--text-primary);
    font: 15px/1.45 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
  main { max-width: 980px; margin: 0 auto; padding: 28px 20px 48px; }
  header { display: flex; align-items: baseline; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  h1 { font-size: 20px; font-weight: 600; margin: 0; }
  h2 { font-size: 15px; font-weight: 600; margin: 0 0 12px; }
  .muted { color: var(--text-secondary); font-size: 13px; }
  .card { background: var(--surface-1); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; }
  .error { display: none; margin-top: 16px; border-color: var(--danger); color: var(--danger); }
  .hero { margin-top: 20px; display: grid; grid-template-columns: minmax(220px, 1fr) 2fr; gap: 16px; }
  .hero .value { font-size: 64px; font-weight: 600; line-height: 1; margin: 8px 0 10px; }
  .tiles { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }
  .tile .value { font-size: 30px; font-weight: 600; margin-top: 4px; }
  .label { font-size: 13px; color: var(--text-secondary); }
  .chart { margin-top: 16px; }
  .legend { display: flex; gap: 18px; font-size: 13px; color: var(--text-secondary); margin-bottom: 8px; }
  .legend i { display: inline-block; width: 10px; height: 10px; border-radius: 3px; margin-right: 6px; vertical-align: -1px; }
  svg { display: block; width: 100%; height: auto; overflow: visible; }
  svg text { fill: var(--text-secondary); font-size: 11px; font-variant-numeric: tabular-nums; }
  .grid line { stroke: var(--grid); }
  .hit { fill: transparent; cursor: default; }
  .hit:hover { fill: var(--text-primary); fill-opacity: .05; }
  #tip { position: fixed; pointer-events: none; display: none; background: var(--surface-1); color: var(--text-primary);
    border: 1px solid var(--border); border-radius: 8px; padding: 8px 10px; font-size: 13px;
    box-shadow: 0 4px 16px rgba(0,0,0,.12); white-space: nowrap; }
  #tip b { display: block; margin-bottom: 2px; }
  details { margin-top: 14px; }
  summary { cursor: pointer; color: var(--text-secondary); font-size: 13px; }
  table { border-collapse: collapse; margin-top: 8px; font-size: 13px; font-variant-numeric: tabular-nums; }
  th, td { padding: 3px 14px 3px 0; text-align: right; }
  th:first-child, td:first-child { text-align: left; }
  th { color: var(--text-secondary); font-weight: 500; }
  @media (max-width: 680px) {
    .hero { grid-template-columns: 1fr; }
    .tiles { grid-template-columns: repeat(2, 1fr); }
  }
</style>
</head>
<body>
<main>
  <header>
    <h1>Skedoo · utenti</h1>
    <span class="muted" id="updated">caricamento…</span>
  </header>
  <div class="card error" id="error"></div>

  <section class="hero">
    <div class="card">
      <div class="label">Collegati adesso (ultimi 5 minuti)</div>
      <div class="value" id="online">–</div>
      <div class="muted" id="online-more"></div>
    </div>
    <div class="tiles">
      <div class="card tile"><div class="label">Nuovi oggi</div><div class="value" id="new">–</div></div>
      <div class="card tile"><div class="label">Ricorrenti oggi</div><div class="value" id="returning">–</div></div>
      <div class="card tile"><div class="label">Sessioni aperte</div><div class="value" id="sessions">–</div></div>
      <div class="card tile"><div class="label">Attivi in 7 giorni</div><div class="value" id="a7">–</div></div>
      <div class="card tile"><div class="label">Attivi in 30 giorni</div><div class="value" id="a30">–</div></div>
      <div class="card tile"><div class="label">Utenti totali</div><div class="value" id="total">–</div></div>
    </div>
  </section>

  <section class="card chart">
    <h2>Utenti al giorno, ultimi 30 giorni</h2>
    <div class="legend">
      <span><i style="background:var(--series-1)"></i>Ricorrenti</span>
      <span><i style="background:var(--series-2)"></i>Nuovi</span>
    </div>
    <svg id="chart" viewBox="0 0 900 240" role="img" aria-label="Utenti nuovi e ricorrenti per giorno"></svg>
    <details>
      <summary>Tabella</summary>
      <table><thead><tr><th>Giorno</th><th>Nuovi</th><th>Ricorrenti</th><th>Totale</th></tr></thead><tbody id="table"></tbody></table>
    </details>
    <p class="muted" id="since"></p>
  </section>
</main>
<div id="tip"></div>

<script>
const REFRESH_MS = 15000;
const NS = "http://www.w3.org/2000/svg";
const $ = id => document.getElementById(id);
const fmt = n => n.toLocaleString("it-IT");
const dayLabel = iso => new Date(iso + "T12:00:00").toLocaleDateString("it-IT", { weekday: "short", day: "numeric", month: "short" });

function el(tag, attrs, parent) {
  const node = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

function niceMax(v) {
  if (v <= 4) return 4;
  const step = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (m * step >= v) return m * step;
  return 10 * step;
}

// colonna con l'estremo in alto arrotondato (4px) e la base dritta sulla linea dello zero
function topRounded(x, y, w, h, r) {
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

function drawChart(days) {
  const svg = $("chart");
  svg.replaceChildren();
  const W = 900, H = 240, left = 34, right = 6, top = 8, bottom = 26;
  const plotW = W - left - right, plotH = H - top - bottom;
  const max = niceMax(Math.max(1, ...days.map(d => d.nuovi + d.ricorrenti)));
  const y = v => top + plotH - (v / max) * plotH;
  const grid = el("g", { class: "grid" }, svg);
  for (let i = 0; i <= 4; i++) {
    const v = (max / 4) * i;
    el("line", { x1: left, x2: W - right, y1: y(v), y2: y(v) }, grid);
    el("text", { x: left - 8, y: y(v) + 4, "text-anchor": "end" }, svg).textContent = fmt(v);
  }
  const slot = plotW / days.length, barW = Math.max(4, slot - 6), GAP = 2;
  days.forEach((d, i) => {
    const x = left + i * slot + (slot - barW) / 2;
    const hR = (d.ricorrenti / max) * plotH, hN = (d.nuovi / max) * plotH;
    const base = top + plotH;
    if (hR > 0) {
      const topSeg = hN === 0;
      el("path", { d: topSeg ? topRounded(x, base - hR, barW, hR, 4) : `M${x},${base}V${base - hR}H${x + barW}V${base}Z`,
                   fill: "var(--series-1)" }, svg);
    }
    if (hN > 0) {
      const yN = base - hR - hN - (hR > 0 ? GAP : 0);
      el("path", { d: topRounded(x, yN, barW, hN, 4), fill: "var(--series-2)" }, svg);
    }
    if (i % 7 === (days.length - 1) % 7) {
      el("text", { x: x + barW / 2, y: H - 6, "text-anchor": "middle" }, svg).textContent =
        new Date(d.data + "T12:00:00").toLocaleDateString("it-IT", { day: "numeric", month: "short" });
    }
    const hit = el("rect", { class: "hit", x: left + i * slot, y: top, width: slot, height: plotH, rx: 4 }, svg);
    hit.addEventListener("mousemove", e => showTip(e, d));
    hit.addEventListener("mouseleave", hideTip);
  });
}

function showTip(e, d) {
  const tip = $("tip");
  tip.innerHTML = "";
  const b = document.createElement("b"); b.textContent = dayLabel(d.data); tip.appendChild(b);
  for (const [label, v] of [["Nuovi", d.nuovi], ["Ricorrenti", d.ricorrenti], ["Totale", d.nuovi + d.ricorrenti]]) {
    const row = document.createElement("div"); row.textContent = `${label}: ${fmt(v)}`; tip.appendChild(row);
  }
  tip.style.display = "block";
  const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  tip.style.left = x + "px";
  tip.style.top = (e.clientY - tip.offsetHeight - 12) + "px";
}
function hideTip() { $("tip").style.display = "none"; }

function render(s) {
  $("online").textContent = fmt(s.online["5m"]);
  $("online-more").textContent = `15 minuti: ${fmt(s.online["15m"])} · 1 ora: ${fmt(s.online["60m"])}`;
  $("new").textContent = fmt(s.oggi.nuovi);
  $("returning").textContent = fmt(s.oggi.ricorrenti);
  $("sessions").textContent = fmt(s.sessioni_aperte);
  $("a7").textContent = fmt(s.attivi_7g);
  $("a30").textContent = fmt(s.attivi_30g);
  $("total").textContent = fmt(s.utenti_totali);
  $("since").textContent = s.dal ? `Dati raccolti dal ${dayLabel(s.dal)}. Utenti con una sessione aperta: ${fmt(s.utenti_con_sessione)}.` : "Nessun dato ancora.";
  drawChart(s.giorni);
  const rows = s.giorni.slice().reverse().map(d => {
    const tr = document.createElement("tr");
    for (const v of [dayLabel(d.data), fmt(d.nuovi), fmt(d.ricorrenti), fmt(d.nuovi + d.ricorrenti)]) {
      const td = document.createElement("td"); td.textContent = v; tr.appendChild(td);
    }
    return tr;
  });
  $("table").replaceChildren(...rows);
}

async function refresh() {
  try {
    const r = await fetch("data", { cache: "no-store" });
    const body = await r.json();
    if (!r.ok) throw new Error(body.errore || `errore ${r.status}`);
    render(body);
    $("error").style.display = "none";
    $("updated").textContent = "aggiornato alle " + new Date().toLocaleTimeString("it-IT", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  } catch (e) {
    $("error").textContent = e.message;
    $("error").style.display = "block";
  }
}
refresh();
setInterval(refresh, REFRESH_MS);
</script>
</body>
</html>
"""

if __name__ == "__main__":
  main()
