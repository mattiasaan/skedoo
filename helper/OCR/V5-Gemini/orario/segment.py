"""
Segmentazione dell'immagine in riquadri e righe (OpenCV).

1. Taglio ricorsivo X-Y: lo sfondo in legno e i bordi neri dei riquadri
   fungono da "spazio vuoto" tra un riquadro e l'altro.
2. Ogni riquadro viene classificato dal colore di fondo.
3. Il pannello rosso "CAMBIO AULA" viene diviso in righe dal profilo
   dell'inchiostro (testo/sfondi diversi dal rosso).
4. Gli altri riquadri vengono divisi in righe di testo (per i motori OCR
   che lavorano meglio una riga alla volta).
"""
from dataclasses import dataclass
from typing import List

import cv2
import numpy as np


# ---------------------------------------------------------------------------
# Taglio X-Y
# ---------------------------------------------------------------------------
def _gap_mask(img: np.ndarray) -> np.ndarray:
    """True dove c'e' 'vuoto': legno (marrone scuro) o bordo nero."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    h, s, v = cv2.split(hsv)
    wood = (h >= 4) & (h <= 24) & (s >= 70) & (v <= 130)
    dark = v <= 75
    return wood | dark


def _content_runs(flags: np.ndarray, mingap: int):
    g = flags.copy()
    n = len(g)
    i = 0
    while i < n:
        if g[i]:
            j = i
            while j < n and g[j]:
                j += 1
            if j - i < mingap:
                g[i:j] = False
            i = j
        else:
            i += 1
    out, s = [], None
    for i, f in enumerate(g):
        if not f and s is None:
            s = i
        if f and s is not None:
            out.append((s, i))
            s = None
    if s is not None:
        out.append((s, n))
    return out


def _xycut(m, x0, y0, x1, y1, out, thr=0.96, mingap=2):
    sub = m[y0:y1, x0:x1]
    if sub.size == 0:
        return
    ry = _content_runs(sub.mean(1) >= thr, mingap)
    rx = _content_runs(sub.mean(0) >= thr, mingap)
    if not ry or not rx:
        return
    x0, y0, x1, y1 = x0 + rx[0][0], y0 + ry[0][0], x0 + rx[-1][1], y0 + ry[-1][1]
    sub = m[y0:y1, x0:x1]
    ry = _content_runs(sub.mean(1) >= thr, mingap)
    rx = _content_runs(sub.mean(0) >= thr, mingap)
    if len(ry) > 1:
        for a, b in ry:
            _xycut(m, x0, y0 + a, x1, y0 + b, out, thr, mingap)
        return
    if len(rx) > 1:
        for a, b in rx:
            _xycut(m, x0 + a, y0, x0 + b, y1, out, thr, mingap)
        return
    out.append((x0, y0, x1 - x0, y1 - y0))


# ---------------------------------------------------------------------------
# Colori
# ---------------------------------------------------------------------------
def nome_colore(bgr) -> str:
    px = np.uint8([[[int(bgr[0]), int(bgr[1]), int(bgr[2])]]])
    h, s, v = [int(x) for x in cv2.cvtColor(px, cv2.COLOR_BGR2HSV)[0, 0]]
    if s < 40 and v > 200:
        return "bianco"
    if 100 <= h <= 135 and s > 150:
        return "blu"
    if (h <= 8 or h >= 170) and s > 180 and v > 120:
        return "rosso"
    if 22 <= h <= 38 and s > 150:
        return "giallo"
    if 45 <= h <= 75 and s > 100:
        return "verde"
    if 45 <= h <= 75 and 20 <= s <= 100:
        return "verde_chiaro"
    if 76 <= h <= 105 and 20 <= s <= 100:
        return "azzurro_chiaro"
    if 8 <= h < 22 and s > 100:
        return "arancio"
    if 8 <= h < 22 and 30 <= s <= 100:
        return "pesca"
    return "altro"


# colore -> famiglia di riquadro
def famiglia_da_colore(colore: str, y: int) -> str:
    if colore == "blu":
        return "titolo"
    if colore == "rosso":
        return "cambio_aula"
    if colore == "giallo":
        return "giallo"
    if colore in ("verde_chiaro", "azzurro_chiaro"):
        return "chiaro"
    if colore == "bianco":
        return "bianco"
    return "info"          # arancio, pesca, verde, altro


@dataclass
class Box:
    x: int
    y: int
    w: int
    h: int
    colore: str
    famiglia: str          # titolo | cambio_aula | giallo | chiaro | bianco | info

    def crop(self, img, pad=0):
        H, W = img.shape[:2]
        return img[max(0, self.y - pad):min(H, self.y + self.h + pad),
                   max(0, self.x - pad):min(W, self.x + self.w + pad)]


def _bordi_rossi(img: np.ndarray, b: "Box", spessore=6, soglia=0.5) -> bool:
    """Lati sinistro e destro del riquadro rossi (rosso vero, non arancio), in media: e' il pannello
    CAMBIO AULA o un suo pezzo. Il pannello e' rosso fino al bordo (sulle foto 0.75-1.0; un lato puo' avere
    una colonna scura); un riquadro con solo una fascia rossa dentro una cornice di altro colore (es.
    "CLASSI IN F.S.L." beige con la scritta su rosso) sta a 0. I lati alto e basso non contano: in un pezzo
    di pannello spezzato uno dei due e' la giunzione nera."""
    c = img[b.y:b.y + b.h, b.x:b.x + b.w]
    if c.shape[1] < 3 * spessore:
        return False
    hsv = cv2.cvtColor(c, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[:, :, 0], hsv[:, :, 1], hsv[:, :, 2]
    rosso = ((h <= 8) | (h >= 170)) & (s > 150) & (v > 100)
    return bool((rosso[:, :spessore].mean() + rosso[:, -spessore:].mean()) / 2 >= soglia)


def _unisci_pannello_rosso(img: np.ndarray, boxes: List["Box"], max_gap=None, tol_x=None) -> List["Box"]:
    """Riunisce i pezzi del pannello CAMBIO AULA spezzati dal taglio X-Y.

    Il primo taglio orizzontale guarda tutta la larghezza dell'immagine: se accanto al pannello c'e' solo
    legno e due righe nere del pannello si toccano, la riga di separazione e' quasi tutta "vuoto" e il
    pannello viene diviso. Il pezzo sotto, quasi tutto nero, finirebbe tra i riquadri informativi (non
    letti) e le sue righe andrebbero perse. Si uniscono i riquadri allineati, attaccati in verticale e con
    i bordi laterali rossi, se almeno uno dei due e' gia' riconosciuto come pannello.

    Distanze relative all'immagine (cartellone ingrandito: una riga nera alta diventa "vuoto" e il taglio la
    sbriciola in pezzi grandi come parole, che restano tra i due pezzi del pannello): i riquadri rimasti
    dentro il pannello riunito si scartano, altrimenti darebbero righe doppie."""
    H, W = img.shape[:2]
    max_gap = max(8, round(0.035 * H)) if max_gap is None else max_gap
    tol_x = max(6, round(0.012 * W)) if tol_x is None else tol_x
    boxes = list(boxes)
    unito = True
    while unito:
        unito = False
        for a in boxes:
            for b in boxes:
                if a is b or b.y < a.y:
                    continue
                gap = b.y - (a.y + a.h)
                if not (0 <= gap <= max_gap and abs(a.x - b.x) <= tol_x
                        and abs((a.x + a.w) - (b.x + b.w)) <= tol_x):
                    continue
                if "cambio_aula" not in (a.famiglia, b.famiglia):
                    continue
                if not (_bordi_rossi(img, a) and _bordi_rossi(img, b)):
                    continue
                x0, x1 = min(a.x, b.x), max(a.x + a.w, b.x + b.w)
                boxes.remove(a)
                boxes.remove(b)
                boxes.append(Box(x0, a.y, x1 - x0, b.y + b.h - a.y, "rosso", "cambio_aula"))
                unito = True
                break
            if unito:
                break
    pannelli = [p for p in boxes if p.famiglia == "cambio_aula"]

    def dentro(b, p, m=2):
        return (b is not p and b.x >= p.x - m and b.y >= p.y - m
                and b.x + b.w <= p.x + p.w + m and b.y + b.h <= p.y + p.h + m)
    return [b for b in boxes if not any(dentro(b, p) for p in pannelli)]


def _puo_essere_entra_esce(img: np.ndarray, b: "Box") -> bool:
    """Un riquadro ENTRA/ESCE/NO LEZ. sta in una colonna, e' basso e ha un colore pieno.

    I riquadri informativi chiari (tabella dei laboratori, DOCENTI ASSENTI, gite, F.S.L.) contengono nomi di
    docenti e non vanno inviati a Gemini. Prima di leggerli non si distinguono con certezza, ma molti si
    riconoscono da forma e colore. Sulle foto i riquadri ENTRA/ESCE/NO LEZ. sono larghi 0.45-0.49
    dell'immagine e alti al massimo 0.14, gialli (H 30, S/V ~255) o bianchi (S <= 1); gli informativi esclusi
    sono larghi su due colonne (0.99), alti come una tabella (0.37-0.49), gialli spenti (S 151, V 174) o
    bianchi sporchi (S 34; V 234). Le soglie lasciano margine ampio da entrambe le parti."""
    H, W = img.shape[:2]
    if b.w > 0.6 * W or b.h > 0.25 * H:
        return False
    med = np.median(img[b.y + 3:b.y + b.h - 3, b.x + 3:b.x + b.w - 3].reshape(-1, 3), axis=0)
    _, s, v = (int(x) for x in cv2.cvtColor(np.uint8([[med]]), cv2.COLOR_BGR2HSV)[0, 0])
    if b.famiglia == "giallo":
        return s > 200 and v > 200
    if b.famiglia == "bianco":
        return s < 25 and v > 245
    return True


def _classifica(img: np.ndarray, x, y, w, h):
    inner = img[y + 3:y + h - 3, x + 3:x + w - 3]
    if inner.size == 0:
        return None
    med = np.median(inner.reshape(-1, 3), axis=0)
    col = nome_colore(med)
    b = Box(x, y, w, h, col, famiglia_da_colore(col, y))
    if b.famiglia == "cambio_aula" and not _bordi_rossi(img, b):
        b.famiglia = "info"     # scritta su fascia rossa dentro un riquadro di altro colore, non un pannello
    elif b.famiglia == "info" and _bordi_rossi(img, b):
        # pannello con tante righe nere o gialle: il colore mediano e' rosso scuro, nero o arancio, ma i lati
        # sono rossi (i riquadri arancio/pesca hanno lati 0). Prima finiva tra i riquadri informativi e si
        # perdevano tutti i cambi aula (2 dicembre in JPEG, 3 giugno rimpicciolito).
        b.colore, b.famiglia = "rosso", "cambio_aula"
    return b


def _escludi_informativi(img: np.ndarray, boxes: List[Box]) -> List[Box]:
    """Riquadri chiari che per forma o colore non possono essere ENTRA/ESCE/NO LEZ.: informativi, quindi non
    letti e non inviati (dopo la divisione dei riquadri attaccati, che puo' renderli piu' bassi)."""
    for b in boxes:
        if b.famiglia in ("giallo", "chiaro", "bianco") and not _puo_essere_entra_esce(img, b):
            b.famiglia = "info"
    return boxes


def _separatori(crop: np.ndarray, min_parte=20, min_spessore=2, quota=0.9):
    """Linee scure orizzontali da bordo a bordo dentro un riquadro chiaro: (inizio, fine) di ognuna, solo se
    sopra e sotto restano almeno `min_parte` px. Scuro = nessun canale sopra 100 (bordo nero e alone JPEG)."""
    frac = (crop.max(axis=2) < 100).mean(axis=1)
    out, s = [], None
    for i, f in enumerate(list(frac >= quota) + [False]):
        if f and s is None:
            s = i
        elif not f and s is not None:
            if i - s >= min_spessore and s >= min_parte and len(frac) - i >= min_parte:
                out.append((s, i))
            s = None
    return out


def _dividi_riquadri_uniti(img: np.ndarray, boxes: List[Box]) -> List[Box]:
    """Divide i riquadri chiari attaccati che il taglio X-Y non separa.

    Due riquadri uno sotto l'altro separati solo da un bordo nero sottile (1 px per riquadro, in mezzo
    l'alone grigio della compressione JPEG) non danno le 2 righe di "vuoto" che servono al taglio: diventano
    un riquadro solo e il secondo finisce nella nota del primo (14 maggio: ESCE ALLE 12.35 dentro ESCE ALLE
    11.45, uscite di 1A, 2OD, 3I, 3J perse). Solo riquadri bianchi/gialli/chiari: dentro il pannello rosso
    le righe nere sono quasi da bordo a bordo."""
    out = []
    for b in boxes:
        if b.famiglia not in ("bianco", "giallo", "chiaro"):
            out.append(b)
            continue
        y0 = 0
        parti = []
        for a, z in _separatori(b.crop(img)) + [(b.h, b.h)]:
            parti.append((y0, a))
            y0 = z
        if len(parti) == 1:
            out.append(b)
            continue
        for a, z in parti:
            p = _classifica(img, b.x, b.y + a, b.w, z - a)
            if p is not None:
                out.append(p)
    return out


def segmenta_riquadri(img: np.ndarray, min_area=300) -> List[Box]:
    m = _gap_mask(img)
    leaves = []
    _xycut(m, 0, 0, img.shape[1], img.shape[0], leaves)
    boxes = []
    for (x, y, w, h) in leaves:
        if w * h < min_area or w < 12 or h < 8:
            continue
        b = _classifica(img, x, y, w, h)
        if b is not None:
            boxes.append(b)
    boxes = _dividi_riquadri_uniti(img, boxes)
    boxes = _escludi_informativi(img, boxes)
    boxes = _unisci_pannello_rosso(img, boxes)
    boxes.sort(key=lambda b: (b.x > img.shape[1] * 0.5, b.y, b.x))
    return boxes


# ---------------------------------------------------------------------------
# Righe
# ---------------------------------------------------------------------------
def _ink_mask(crop: np.ndarray, ref_bgr, tol=90) -> np.ndarray:
    d = np.abs(crop.astype(np.int16) - np.array(ref_bgr, dtype=np.int16)).sum(axis=2)
    return d > tol


def _spans(frac: np.ndarray, thr: float, min_h: int, merge_gap: int):
    on = frac > thr
    spans, s = [], None
    for i, f in enumerate(on):
        if f and s is None:
            s = i
        if (not f) and s is not None:
            spans.append([s, i])
            s = None
    if s is not None:
        spans.append([s, len(on)])
    merged = []
    for sp in spans:
        if merged and sp[0] - merged[-1][1] < merge_gap:
            merged[-1][1] = sp[1]
        else:
            merged.append(sp)
    return [(a, b) for a, b in merged if b - a >= min_h]


def _bg_ref(crop: np.ndarray, margin=5):
    """Colore di fondo: mediana dei bordi sinistro/destro/alto/basso."""
    h, w = crop.shape[:2]
    mg = min(margin, max(1, w // 4), max(1, h // 4))
    strips = [crop[:, :mg].reshape(-1, 3), crop[:, -mg:].reshape(-1, 3),
              crop[:mg, :].reshape(-1, 3), crop[-mg:, :].reshape(-1, 3)]
    return np.median(np.vstack(strips), axis=0)


def _trim_x(ink_rows: np.ndarray, pad=6):
    cols = np.where(ink_rows.sum(axis=0) > 0)[0]
    if len(cols) == 0:
        return 0, ink_rows.shape[1]
    return max(0, cols[0] - pad), min(ink_rows.shape[1], cols[-1] + 1 + pad)


@dataclass
class Riga:
    y0: int
    y1: int
    x0: int            # ritaglio "ampio" (con un po' di sfondo attorno al testo)
    x1: int
    sospetta: bool = False        # righe fuse e divise per stima
    tx0: int = -1      # ritaglio "stretto" (solo sfondo della riga, senza rosso)
    tx1: int = -1


def _ink_non_rosso(panel: np.ndarray, margine=60, vmin=80) -> np.ndarray:
    """Contenuto = pixel ne' 'rossastri' (R non domina G e B) ne' quasi neri.
    Cosi' contano sia il testo chiaro su sfondo nero, sia gli sfondi colorati
    (giallo, blu, verde...), mentre rosso del pannello, fili di rosso scuro e
    sfondo nero tra le righe restano 'vuoto'."""
    p = panel.astype(np.int16)
    b, g, r = p[:, :, 0], p[:, :, 1], p[:, :, 2]
    non_rosso = (r - np.maximum(g, b)) < margine
    non_nero = p.max(axis=2) >= vmin
    return non_rosso & non_nero


def _non_rossastro(panel: np.ndarray, margine=60) -> np.ndarray:
    p = panel.astype(np.int16)
    return (p[:, :, 2] - np.maximum(p[:, :, 1], p[:, :, 0])) < margine


def _trim_x_bg(nr_span: np.ndarray, pad=2):
    """Estremi orizzontali dello sfondo della riga (nero o colorato), senza il rosso."""
    frac = nr_span.mean(axis=0)
    cols = np.where(frac > 0.25)[0]
    if len(cols) == 0:
        return 0, nr_span.shape[1]
    return max(0, cols[0] - pad), min(nr_span.shape[1], cols[-1] + 1 + pad)


def righe_pannello(panel: np.ndarray) -> List[Riga]:
    """Righe del pannello rosso 'CAMBIO AULA' (anche testo bianco su rosso o su nero)."""
    ink = _ink_non_rosso(panel)
    nr = _non_rossastro(panel)
    nr[:, :2] = False
    nr[:, -2:] = False
    ink[:, :2] = False
    ink[:, -2:] = False
    frac = ink.mean(axis=1)
    spans = _spans(frac, thr=0.012, min_h=6, merge_gap=1)
    if not spans:
        return []
    # passo tra righe consecutive (stabile anche se alcune righe sono solo testo)
    starts = [a for a, _ in spans]
    diffs = sorted(starts[i + 1] - starts[i] for i in range(len(starts) - 1))
    pitch = diffs[len(diffs) // 2] if diffs else 16
    out = []
    for a, b in spans:
        h = b - a
        if pitch >= 10 and h > 1.5 * pitch:        # righe fuse (sfondi colorati adiacenti)
            for (ya, yb, sosp) in _dividi_blob(panel, ink, a, b, pitch):
                tx0, tx1 = _trim_x_bg(nr[ya:yb])
                x0, x1 = _trim_x(ink[ya:yb])
                out.append(Riga(ya, yb, x0, x1, sospetta=sosp, tx0=tx0, tx1=tx1))
        else:
            tx0, tx1 = _trim_x_bg(nr[a:b])
            x0, x1 = _trim_x(ink[a:b])
            out.append(Riga(a, b, x0, x1, tx0=tx0, tx1=tx1))
    return out


def _dividi_blob(panel, ink, a, b, pitch):
    """Divide un blocco di righe adiacenti usando i cambi di colore di sfondo."""
    h = b - a
    k_atteso = max(2, int(round((h + 2) / pitch)))
    seg = panel[a:b].astype(np.int16)
    m = ink[a:b]
    cols = []
    for y in range(h):
        px = seg[y][m[y]]
        cols.append(np.median(px, axis=0) if len(px) > 6 else np.array([-999, -999, -999]))
    cols = np.array(cols)
    diff = np.abs(np.diff(cols, axis=0)).sum(axis=1)
    cand = [(float(d), i + 1) for i, d in enumerate(diff) if d > 100]
    cand.sort(reverse=True)
    cuts = []
    for d, y in cand:
        if y < 6 or h - y < 6:
            continue
        if all(abs(y - c) >= 7 for c in cuts):
            cuts.append(y)
    cuts.sort()
    if len(cuts) == k_atteso - 1:
        edges = [0] + cuts + [h]
        return [(a + edges[i], a + edges[i + 1], False) for i in range(len(edges) - 1)]
    # fallback: parti uguali (segnalato)
    step = h / k_atteso
    return [(int(a + i * step), int(a + (i + 1) * step), True) for i in range(k_atteso)]


def righe_testo(box_crop: np.ndarray) -> List[Riga]:
    """Righe di testo di un riquadro qualsiasi (sfondo uniforme)."""
    ref = _bg_ref(box_crop, margin=4)
    ink = _ink_mask(box_crop, ref, tol=120)
    ink[:3, :] = False
    ink[-3:, :] = False
    ink[:, :3] = False
    ink[:, -3:] = False
    frac = ink.mean(axis=1)
    spans = _spans(frac, thr=0.004, min_h=5, merge_gap=3)
    out = []
    for a, b in spans:
        x0, x1 = _trim_x(ink[a:b])
        out.append(Riga(a, b, x0, x1))
    return out


def ritaglia_riga(src: np.ndarray, r: Riga, pad=1, stretto=False) -> np.ndarray:
    H, W = src.shape[:2]
    x0, x1 = (r.tx0, r.tx1) if (stretto and r.tx0 >= 0) else (r.x0, r.x1)
    return src[max(0, r.y0 - pad):min(H, r.y1 + pad), max(0, x0 - pad):min(W, x1 + pad)]
