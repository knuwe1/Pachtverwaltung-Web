"""CSV-Exporte der Web-Anwendung ohne Formeln (Core #12): alle über pachtkern.csv_sicher."""
import csv
import io
from pathlib import Path

import pachtserver
from pachtserver import raeumliche_abfrage as ra


def test_keine_ungeschuetzten_csv_writer():
    paket = Path(pachtserver.__file__).parent
    funde = [d.name for d in paket.rglob("*.py")
             if "csv.writer(" in d.read_text("utf-8") or "csv.DictWriter(" in d.read_text("utf-8")]
    assert funde == []


def test_abfrage_export_entschaerft():
    treffer = [{"vertragsnummer": "V-1", "paechter_name": "=HYPERLINK(\"http://x\")", "los_bezeichnung": "@A1",
                "nutzungsart": "Acker", "status": "AKTIV", "flaeche_m2": -1.5, "im_gebiet_m2": 2.0, "anteil": 50.0,
                "abstand_m": None, "gebiete": ["+Gebiet"]}]
    zeilen = list(csv.reader(io.StringIO(ra.export_csv(treffer).decode("utf-8-sig")), delimiter=";"))
    z = zeilen[1]
    assert z[1] == "'=HYPERLINK(\"http://x\")" and z[2] == "'@A1" and z[-1] == "'+Gebiet"
    assert z[5] == "-1,5"  # Zahlen bleiben Zahlen
