"""Il JSON della V5 deve essere quello della V4: stessa immagine, stesso testo letto -> stesso risultato.
Usa le immagini di test_images e motori finti (nessuna rete, nessun Ollama)."""
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from gemini_ocr import pipeline as G
from gemini_ocr.config import load_config
from gemini_ocr.v4 import pipeline as V4

IMAGES = sorted((HERE / "test_images").glob("*.*"))[:4]

TESTI = {
    "titolo": ["LUNEDÌ 16 NOVEMBRE"],
    "riga": ["3 C/T : 11.45 - 13.25 AULA B207"],
    "riquadro": ["ENTRA ALLE 09.00", "1 F + 4 J*", "* posticipa 1° a 2°"],
    "info": ["DOCENTI ASSENTI", "ROSSI"],
}


def testo(uid, kind):
    """Testo finto ma vario: alcune righe con un'altra classe per esercitare i controlli tra voci."""
    if kind == "riga" and uid.endswith(("1", "5")):
        return ["1 A : 08.00 - 09.00 AULA D205"]
    return list(TESTI[kind])


class FintoV4:
    """Motore della V4: un ritaglio alla volta."""
    name, model, scale = "finto", "finto", 2
    kinds = {"riga", "riquadro", "titolo", "info"}

    def __init__(self):
        self.uids = []

    def supports(self, kind):
        return kind in self.kinds

    def read(self, crop, kind):
        return testo(self._uid, kind)


class FintoGemini:
    name, model, scale = "finto", "finto", 2
    kinds = FintoV4.kinds

    def __init__(self, mancanti=()):
        self.chiamate = 0
        self.mancanti = set(mancanti)

    def supports(self, kind):
        return kind in self.kinds

    def read_batch(self, items):
        self.chiamate += 1
        return {uid: testo(uid, kind) for uid, kind, _ in items if uid not in self.mancanti}


def senza_tempo(res):
    res = dict(res)
    res.pop("estratto_il")
    return res


@unittest.skipUnless(IMAGES, "nessuna immagine in test_images")
class TestStessoJsonDellaV4(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()
        self.cfg["anno"] = 2026
        self.cfg["salva_ritagli"] = False

    def v4(self, img):
        engine = FintoV4()
        original = V4.leggi_unita

        def leggi(unit, eng, log=print):        # il motore finto deve sapere quale unità legge
            engine._uid = unit.uid
            return original(unit, eng, log=log)

        V4.leggi_unita = leggi
        try:
            return V4.processa_immagine(img, engine, self.cfg, outdir=None, log=lambda m: None)
        finally:
            V4.leggi_unita = original

    def test_stesso_json(self):
        for img in IMAGES:
            with self.subTest(img=img.name):
                engine = FintoGemini()
                atteso = senza_tempo(self.v4(img))
                ottenuto = senza_tempo(G.processa_immagine(img, engine, self.cfg, log=lambda m: None))
                self.assertEqual(ottenuto, atteso)
                self.assertEqual(engine.chiamate, 1)        # un cartellone = una richiesta
                self.assertGreater(ottenuto["n_voci"], 0)

    def test_unita_non_restituita_diventa_bassa(self):
        img = IMAGES[0]
        cfg = self.cfg
        units = G.costruisci_unita(__import__("cv2").imread(str(img)), img.stem, cfg)
        righe = [u.uid for u in units if u.kind == "riga"]
        self.assertTrue(righe)
        res = G.processa_immagine(img, FintoGemini(mancanti={righe[0]}), cfg, log=lambda m: None)
        voce = next(v for v in res["cambi_aula"] if v["unit_id"] == righe[0])
        self.assertEqual(voce["affidabilita"], "bassa")
        self.assertIn("lettura_fallita", voce["motivi"])
        self.assertEqual(res["stato"], "da_verificare")

    def test_salva_ritagli(self):
        import tempfile
        img = IMAGES[0]
        cfg = dict(self.cfg, salva_ritagli=True)
        with tempfile.TemporaryDirectory() as out:
            res = G.processa_immagine(img, FintoGemini(), cfg, outdir=out, log=lambda m: None)
            self.assertTrue(any(Path(out, f"{img.stem}_ritagli").iterdir()))
        for voce in res["da_verificare"]:
            self.assertTrue(voce["ritaglio"].startswith(f"{img.stem}_ritagli/"))


class TestTitoloAbbreviato(unittest.TestCase):
    def test_espandi_giorno(self):
        casi = {"MER. 25 NOVEMBRE": "MERCOLEDÌ 25 NOVEMBRE", "mar 3 marzo": "MARTEDÌ 3 marzo",
                "GIO.26 NOVEMBRE": "GIOVEDÌ 26 NOVEMBRE", "VEN 27 NOVEMBRE": "VENERDÌ 27 NOVEMBRE",
                "SAB. 28 NOVEMBRE": "SABATO 28 NOVEMBRE", "MERC. 25 NOVEMBRE": "MERCOLEDÌ 25 NOVEMBRE",
                "LUNEDÌ 16 NOVEMBRE": "LUNEDÌ 16 NOVEMBRE",       # già per intero: invariato
                "LUNEDI 16 NOVEMBRE": "LUNEDI 16 NOVEMBRE",
                "MA 3 MARZO": "MA 3 MARZO",                       # troppo corto / ambiguo: invariato
                "25 NOVEMBRE": "25 NOVEMBRE", "": ""}
        for testo, atteso in casi.items():
            with self.subTest(testo=testo):
                self.assertEqual(G.espandi_giorno(testo), atteso)

    def test_titolo_abbreviato_e_affidabile(self):
        cfg = dict(load_config(), anno=2026)
        from gemini_ocr.v4 import parse as P
        valuta = V4.valuta
        t = P.parse_title(G.espandi_giorno("MER. 25 NOVEMBRE"), cfg)
        self.assertEqual((t.giorno, t.iso), ("MERCOLEDÌ", "2026-11-25"))
        self.assertEqual(valuta(t).affidabilita, "alta")
        sbagliato = P.parse_title(G.espandi_giorno("GIO. 25 NOVEMBRE"), cfg)   # 25/11/2026 è mercoledì
        self.assertEqual(valuta(sbagliato).affidabilita, "bassa")


class TestSecondoRiquadroBlu(unittest.TestCase):
    """Il 1 dicembre il riquadro ATTIVITA' MODULARE, blu come il titolo, sostituiva il titolo già letto:
    titolo 'bassa' e cartellone da verificare anche se la data era giusta."""

    TITOLO = ["MARTEDÌ 01 DICEMBRE"]
    MODULARE = ["ATTIVITÀ MODULARE", "1 MAQ 14.30 - 17.30 LAB. D202", "ROBOTICA EDUCATIVA"]

    def setUp(self):
        import numpy as np
        import cv2
        self.cfg = dict(load_config(), anno=2026, salva_ritagli=False)
        img = np.full((452, 604, 3), (20, 50, 100), np.uint8)              # legno
        cv2.rectangle(img, (7, 8), (601, 40), (255, 0, 0), -1)            # titolo
        cv2.rectangle(img, (7, 339), (287, 386), (255, 0, 0), -1)         # attività modulare
        self.img = img

    def leggi(self, primo, secondo):
        class Motore(FintoGemini):
            def read_batch(self, items):
                titoli = [uid for uid, kind, _ in items if kind == "titolo"]
                return {uid: (primo if uid == titoli[0] else secondo) for uid in titoli}
        units = G.costruisci_unita(self.img, "cartellone", self.cfg)
        self.assertEqual([u.kind for u in units], ["titolo", "titolo"])
        return G.processa_array(self.img, "cartellone.png", Motore(), self.cfg, log=lambda m: None)

    def test_titolo_gia_letto_non_viene_sostituito(self):
        res = self.leggi(self.TITOLO, self.MODULARE)
        self.assertEqual(res["data_iso"], "2026-12-01")
        self.assertEqual(res["titolo_unit_id"], "cartellone_01_titolo")
        self.assertEqual(res["titolo_affidabilita"], "alta")
        self.assertEqual(res["stato"], "completo")
        self.assertEqual(res["da_verificare"], [])

    def test_titolo_illeggibile_resta_da_verificare(self):
        res = self.leggi(self.MODULARE, self.MODULARE)
        self.assertIsNone(res["data_iso"])
        self.assertEqual(res["titolo_affidabilita"], "bassa")
        self.assertEqual(res["stato"], "da_verificare")

    def test_titolo_letto_dopo_un_riquadro_illeggibile(self):
        res = self.leggi(self.MODULARE, self.TITOLO)
        self.assertEqual(res["data_iso"], "2026-12-01")
        self.assertEqual(res["titolo_unit_id"], "cartellone_02_titolo")
        self.assertEqual(res["titolo_affidabilita"], "alta")


class TestAltroRiquadroNellaNota(unittest.TestCase):
    """Se due riquadri vengono letti come uno, le classi del secondo finiscono nella nota del primo: la voce
    non puo' restare 'alta' (14 maggio: uscite di 1A, 2OD, 3I, 3J perse in silenzio)."""

    def leggi(self, testo):
        import numpy as np
        import cv2
        cfg = dict(load_config(), anno=2026, salva_ritagli=False)
        img = np.full((452, 604, 3), (20, 50, 100), np.uint8)
        cv2.rectangle(img, (7, 8), (601, 40), (255, 0, 0), -1)
        cv2.rectangle(img, (7, 60), (290, 160), (204, 255, 205), -1)

        class Motore(FintoGemini):
            def read_batch(self, items):
                return {uid: (["GIOVEDÌ 14 MAGGIO"] if kind == "titolo" else testo) for uid, kind, _ in items}
        return G.processa_array(img, "cartellone.png", Motore(), cfg, log=lambda m: None)

    def test_intestazione_nella_nota(self):
        res = self.leggi(["ESCE ALLE 11.45", "1 F + 1 L", "ESCE ALLE 12.35", "1 A + 2 OD"])
        voce = res["uscite"][0]
        self.assertEqual(voce["affidabilita"], "bassa")
        self.assertIn("altro_riquadro_nella_nota", voce["motivi"])

    def test_nota_normale_resta_alta(self):
        res = self.leggi(["ESCE ALLE 11.45", "1 F + 1 L*", "* ROSSI anticipa 6° a 4° (301)"])
        self.assertEqual(res["uscite"][0]["affidabilita"], "alta")


class TestColoreRiquadri(unittest.TestCase):
    def setUp(self):
        self.cfg = load_config()

    def test_no_lez_di_qualsiasi_colore(self):
        for hint in ("bianco", "giallo", "chiaro"):
            with self.subTest(hint=hint):
                r = G.parse_riquadro(["NO LEZ. POM.", "4 E"], hint, self.cfg)
                self.assertEqual((r.kind, [c.classe for c in r.classi]), ("nolez", ["4E"]))
                self.assertEqual(V4.valuta(r).affidabilita, "alta")

    def test_tutte_le_classi(self):
        """31 marzo: 'ESCE ALLE 16.10 / TUTTE LE CLASSI' era una voce bassa senza classi (non mostrata)."""
        r = G.parse_riquadro(["ESCE ALLE 16.10", "TUTTE LE CLASSI"], "chiaro", self.cfg)
        self.assertEqual([c.classe for c in r.classi], self.cfg["classi_valide"])
        self.assertEqual(r.note_lines, [])
        esito = V4.valuta(r)
        self.assertEqual((esito.affidabilita, esito.motivi), ("media", ["tutte_le_classi"]))

    def test_entra_esce_col_colore_sbagliato_restano_bassa(self):
        r = G.parse_riquadro(["ESCE ALLE 12.35", "1 D"], "giallo", self.cfg)
        self.assertIn("colore_giallo_incoerente_con_esce", r.problems)
        self.assertEqual(V4.valuta(r).affidabilita, "bassa")
        r = G.parse_riquadro(["ENTRA ALLE 09.00", "1 D"], "bianco", self.cfg)
        self.assertEqual(V4.valuta(r).affidabilita, "bassa")


class TestConfig(unittest.TestCase):
    def test_config_della_v4_piu_gemini(self):
        cfg = load_config()
        self.assertTrue(cfg["orari_noti"])                   # chiavi della V4 in config.json
        self.assertTrue(cfg["classi_valide"])                # elenchi/ di questa cartella
        self.assertTrue(cfg["gemini"]["models"])
        self.assertNotIn("ollama", cfg)


if __name__ == "__main__":
    unittest.main()
