"""Segmentazione su cartelloni sintetici (le immagini vere non sono nel repo)."""
import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from orario.segment import righe_pannello, segmenta_riquadri

LEGNO = (20, 50, 100)       # BGR: marrone scuro, "vuoto" per il taglio X-Y
ROSSO = (0, 0, 220)
NERO = (0, 0, 0)
BIANCO = (255, 255, 255)
BLU = (255, 0, 0)

PX0, PX1 = 337, 602         # pannello CAMBIO AULA nella colonna destra, come sul cartellone
LARGA = (346, 593)          # giunzione nera: bordo rosso di ~9 px ai lati
STRETTA = (380, 560)        # riga nera attorno al testo
AMPIA = (352, 587)          # riga nera piu' larga (sotto la giunzione): pezzo di pannello quasi tutto nero


def _testo(img, s, x, y, scala=0.33):
    cv2.putText(img, s, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scala, BIANCO, 1, cv2.LINE_AA)


def cartellone(righe, giunzione=None, sotto=None):
    """Cartellone 604x452 come quello della scuola: titolo blu in alto, un riquadro bianco a sinistra e,
    a destra, il pannello rosso con intestazione e righe nere alte 12 px.

    Con `giunzione` = i, tra la riga i e la successiva c'e' una fascia nera larga quasi quanto il pannello
    al posto del filo rosso. Con accanto solo legno, quella fascia e' quasi tutta "vuoto" sull'intera
    larghezza del cartellone: e' cosi' che il taglio X-Y spezzava il pannello. Le righe dopo la giunzione
    sono piu' larghe, cosi' il pezzo sotto e' quasi tutto nero e prima finiva tra i riquadri informativi."""
    img = np.full((452, 604, 3), LEGNO, np.uint8)
    cv2.rectangle(img, (7, 8), (601, 40), BLU, -1)
    _testo(img, "MERCOLEDI 02 DICEMBRE", 200, 30, 0.6)
    cv2.rectangle(img, (7, 49), (291, 88), BIANCO, -1)
    y = 240
    cv2.rectangle(img, (PX0, y), (PX1 - 1, y + 30 + 16 * len(righe) + 6), ROSSO, -1)
    _testo(img, "CAMBI DI AULA", 420, y + 18)
    y += 30
    for i, s in enumerate(righe):
        x0, x1 = AMPIA if giunzione is not None and i > giunzione else STRETTA
        cv2.rectangle(img, (x0, y), (x1, y + 11), NERO, -1)
        _testo(img, s, STRETTA[0] + 4, y + 9)
        if i == giunzione:
            cv2.rectangle(img, (LARGA[0], y + 12), (LARGA[1], y + 15), NERO, -1)
        y += 16
    if sotto is not None:   # riquadro scuro sotto il pannello, senza bordi rossi
        cv2.rectangle(img, (PX0, y + 14), (PX1 - 1, y + 60), sotto, -1)
        _testo(img, "DOCENTI ASSENTI", PX0 + 20, y + 40)
    return img


def spezzato(sotto=None):
    """Il pannello si spezza tra la riga 3 (1 MAQ) e la 4 (2 B), come il 2 dicembre."""
    return cartellone(RIGHE, giunzione=3, sotto=sotto)


RIGHE = ["1 A : 09.50 - 10.40 AULA B215", "1 D : 09.00 - 09.50 AULA D206",
         "1 G : 09.00 - 09.50 AULA B110", "1 MAQ : 14.30 - 17.10 AULA B204",
         "2 B : 09.00 - 09.50 AULA B112", "16.20 - 17.10 AULA B004",
         "3 L : 10.55 - 13.25 BIBLIOTECA", "14.30 - 16.10 LAB. B116"]


def destra(img):
    return [b for b in segmenta_riquadri(img) if b.x > img.shape[1] * 0.5]


class TestPannelloSpezzato(unittest.TestCase):
    def test_pannello_resta_intero(self):
        img = spezzato()
        pannelli = [b for b in destra(img) if b.famiglia == "cambio_aula"]
        self.assertEqual(len(pannelli), 1)
        p = pannelli[0]
        self.assertLessEqual(p.y, 242)
        self.assertGreaterEqual(p.y + p.h, 240 + 30 + 16 * len(RIGHE))
        righe = righe_pannello(p.crop(img))
        self.assertEqual(len(righe), 1 + len(RIGHE))       # intestazione + righe
        self.assertFalse(any(r.sospetta for r in righe))

    def test_nessun_pezzo_finisce_tra_gli_info(self):
        self.assertEqual([b.famiglia for b in destra(spezzato())], ["cambio_aula"])

    def test_riquadro_sotto_il_pannello_non_viene_unito(self):
        for nome, colore in (("verde", (0, 160, 0)), ("arancio", (0, 140, 255))):
            with self.subTest(colore=nome):
                img = spezzato(sotto=colore)
                famiglie = [b.famiglia for b in destra(img)]
                self.assertEqual(famiglie, ["cambio_aula", "info"])

    def test_fascia_rossa_in_un_riquadro_beige_non_e_un_pannello(self):
        """'CLASSI IN F.S.L. : 5 MAT + 5 T' (19 novembre): riquadro beige con la scritta su una fascia rossa
        che ne copre quasi tutto l'interno. Il colore mediano e' rosso, ma non e' un pannello CAMBIO AULA:
        prima le sue 'righe' diventavano voci bassa senza orari."""
        img = cartellone(RIGHE[:4])
        cv2.rectangle(img, (PX0, 190), (PX1 - 1, 220), (200, 215, 220), -1)
        cv2.rectangle(img, (PX0 + 6, 194), (PX1 - 7, 215), ROSSO, -1)
        _testo(img, "CLASSI IN F.S.L. : 5 MAT + 5 T", PX0 + 20, 208)
        self.assertEqual([b.famiglia for b in destra(img)], ["info", "cambio_aula"])

    def test_pannello_quasi_tutto_nero(self):
        """Righe nere alte e attaccate (filo rosso di 2 px): il nero copre ~70% del pannello e il colore mediano
        non e' rosso, ma i lati si'. Prima il pannello finiva tra i riquadri informativi e si perdevano tutti i
        cambi aula (2 dicembre ricompresso in JPEG: mediana BGR 9,5,88)."""
        img = cartellone([])
        y = 240
        cv2.rectangle(img, (PX0, y), (PX1 - 1, y + 16 + 16 * len(RIGHE) + 2), ROSSO, -1)
        _testo(img, "CAMBI DI AULA", 420, y + 12)
        y += 16
        for s in RIGHE:
            cv2.rectangle(img, (AMPIA[0], y), (AMPIA[1], y + 13), NERO, -1)
            _testo(img, s, AMPIA[0] + 30, y + 10)
            y += 16
        pannelli = [b for b in destra(img) if b.famiglia == "cambio_aula"]
        self.assertEqual(len(pannelli), 1)
        self.assertEqual(len(righe_pannello(pannelli[0].crop(img))), 1 + len(RIGHE))

    def test_pezzi_lontani_in_un_cartellone_grande(self):
        """Cartellone a 2x: una riga nera alta diventa "vuoto" e il taglio la sbriciola, lasciando i due pezzi
        del pannello a ~30 px. Le distanze per riunirli sono relative all'immagine (prima: 8 px fissi)."""
        img = cv2.resize(cartellone([]), None, fx=2, fy=2, interpolation=cv2.INTER_NEAREST)
        x0, x1 = 2 * PX0, 2 * PX1 - 1
        for ya, yb in ((480, 614), (644, 782)):
            cv2.rectangle(img, (x0, ya), (x1, yb), ROSSO, -1)
            for y in range(ya + 8, yb - 24, 32):
                cv2.rectangle(img, (2 * STRETTA[0], y), (2 * STRETTA[1], y + 23), NERO, -1)
                _testo(img, "1 A : 09.50 - 10.40 AULA B215", 2 * STRETTA[0] + 8, y + 17, 0.66)
        pannelli = [b for b in destra(img) if b.famiglia == "cambio_aula"]
        self.assertEqual(len(pannelli), 1)
        self.assertEqual((pannelli[0].y, pannelli[0].y + pannelli[0].h), (480, 783))

    def test_pannello_normale_invariato(self):
        img = cartellone(RIGHE[:4])
        pannelli = [b for b in destra(img) if b.famiglia == "cambio_aula"]
        self.assertEqual(len(pannelli), 1)
        self.assertEqual(len(righe_pannello(pannelli[0].crop(img))), 5)


VERDE_CHIARO = (204, 255, 205)


def colonna_sinistra(separatore):
    """Due riquadri verde chiaro (ESCE ALLE 11.45 e ESCE ALLE 12.35) uno sotto l'altro, con in mezzo le righe
    di `separatore` (colori BGR dall'alto). Accanto, un pannello rosso perche' il taglio X-Y guardi la colonna."""
    img = cartellone(RIGHE[:4])
    y = 235
    cv2.rectangle(img, (5, y), (299, y + 36), VERDE_CHIARO, -1)
    _testo(img, "ESCE ALLE 11.45", 90, y + 14, 0.45)
    _testo(img, "1 F + 1 L + 3 L", 90, y + 30, 0.45)
    y += 37
    for colore in separatore:
        cv2.line(img, (5, y), (299, y), colore, 1)
        y += 1
    cv2.rectangle(img, (5, y), (299, y + 65), VERDE_CHIARO, -1)
    _testo(img, "ESCE ALLE 12.35", 90, y + 14, 0.45)
    _testo(img, "1 A + 2 OD + 3 I* + 3 J**", 60, y + 30, 0.45)
    return img


def sinistra(img):
    return [b for b in segmenta_riquadri(img) if b.x < img.shape[1] * 0.5 and b.famiglia != "titolo"]


class TestRiquadriAttaccati(unittest.TestCase):
    def test_bordo_sottile_divide_i_riquadri(self):
        """14 maggio: bordo nero di 1 px per riquadro e in mezzo l'alone grigio del JPEG (non abbastanza scuro
        per il taglio X-Y): prima i due riquadri diventavano uno e il secondo finiva nella nota del primo."""
        img = colonna_sinistra([NERO, (80, 85, 90), (80, 85, 90), NERO])
        boxes = sinistra(img)
        self.assertEqual([b.famiglia for b in boxes if b.y >= 230], ["chiaro", "chiaro"])
        alto, basso = [b for b in boxes if b.y >= 230]
        self.assertLessEqual(alto.y + alto.h, 273)
        self.assertGreaterEqual(basso.y, 273)

    def test_riquadro_senza_separatore_resta_intero(self):
        img = colonna_sinistra([VERDE_CHIARO, VERDE_CHIARO, VERDE_CHIARO, VERDE_CHIARO])
        self.assertEqual([b.famiglia for b in sinistra(img) if b.y >= 230], ["chiaro"])

    def test_linea_sottile_non_divide(self):
        """Una sola riga scura (riga di tabella, sottolineatura) non e' un bordo tra due riquadri."""
        img = colonna_sinistra([VERDE_CHIARO, NERO, VERDE_CHIARO, VERDE_CHIARO])
        self.assertEqual([b.famiglia for b in sinistra(img) if b.y >= 230], ["chiaro"])


def bgr(h, s, v):
    return tuple(int(x) for x in cv2.cvtColor(np.uint8([[[h, s, v]]]), cv2.COLOR_HSV2BGR)[0, 0])


class TestRiquadriInformativi(unittest.TestCase):
    """I riquadri informativi chiari contengono nomi di docenti: quelli che per forma o colore non possono
    essere ENTRA/ESCE/NO LEZ. non vanno letti (ne' inviati a Gemini). Colori e proporzioni dai cartelloni veri."""

    def famiglia(self, x0, y0, x1, y1, colore):
        img = cartellone(RIGHE[:4])
        cv2.rectangle(img, (x0, y0), (x1, y1), colore, -1)
        _testo(img, "TESTO", x0 + 20, y0 + 20)
        return next(b.famiglia for b in segmenta_riquadri(img) if abs(b.y - y0) <= 2 and abs(b.x - x0) <= 2)

    def test_riquadri_entra_esce_no_lez_restano(self):
        for nome, colore in (("giallo", bgr(30, 254, 255)), ("chiaro", bgr(59, 51, 255)),
                             ("chiaro", bgr(90, 51, 255)), ("bianco", bgr(0, 0, 255))):
            with self.subTest(colore=colore):
                self.assertEqual(self.famiglia(7, 120, 291, 156, colore), nome)
        self.assertEqual(self.famiglia(7, 120, 291, 186, bgr(59, 51, 255)), "chiaro")   # con due righe di note

    def test_largo_su_due_colonne(self):           # DOCENTI ASSENTI
        self.assertEqual(self.famiglia(7, 400, 597, 445, bgr(90, 51, 255)), "info")

    def test_alto_come_una_tabella(self):           # LABORATORI DI ORIENTAMENTO
        self.assertEqual(self.famiglia(7, 100, 291, 230, bgr(45, 2, 255)), "info")

    def test_giallo_spento(self):                   # MUSE - TRENTO
        self.assertEqual(self.famiglia(7, 120, 291, 156, bgr(22, 160, 174)), "info")

    def test_bianco_sporco(self):                   # GITA DI CLASSE, FORMAZIONE SCUOLA LAVORO
        for colore in (bgr(13, 34, 253), bgr(27, 11, 234)):
            with self.subTest(colore=colore):
                self.assertEqual(self.famiglia(7, 120, 291, 156, colore), "info")


if __name__ == "__main__":
    unittest.main()
