"""Prüflisten der Sicherheit in Kapitel 9 der Dokumentation (kern/docs/09-nachweise.md): ASVS-Tabelle vollständig, Status
gültig, Zusammenfassung stimmt; Grundschutz-Bausteine mit der angegebenen Zahl von Anforderungen."""
import re
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NACHWEISE = REPO / "kern/docs/09-nachweise.md"
STATUS = {"erfüllt", "teilweise", "Betrieb", "offen", "n. z."}
UMSETZUNG = {"ja", "teilweise", "nein", "entbehrlich"}


def _zeilen(text: str, muster: str) -> list[list[str]]:
    return [[z.strip() for z in zeile.strip().strip("|").split("|")]
            for zeile in text.splitlines() if re.match(muster, zeile)]


def _abschnitt(nr: str) -> str:
    """Abschnitt „## 9.n …“ bis zum nächsten Abschnitt derselben Ebene."""
    text = NACHWEISE.read_text(encoding="utf-8")
    return re.search(rf"^## {re.escape(nr)} .*?(?=^## |\Z)", text, re.M | re.S).group(0)


def test_asvs_stufe2_vollstaendig():
    soll = [z for z in (REPO / "server/tests/daten/asvs-4.0.3-stufe2.txt").read_text().splitlines()
            if z and not z.startswith("#")]
    assert len(soll) == 259
    text = _abschnitt("9.3")
    zeilen = _zeilen(text, r"^\| \d+\.\d+\.\d+ \|")
    assert [z[0] for z in zeilen] == soll, "jede Anforderung genau einmal, in der Reihenfolge des Standards"
    for z in zeilen:
        assert len(z) == 4 and z[2] in STATUS and z[3], z
    anzahl = Counter(z[2] for z in zeilen)
    for status, n in anzahl.items():
        assert re.search(rf"^\| {re.escape(status)} \| [^|]+ \| {n} \|$", text, re.M), f"Zusammenfassung {status}"
    offen = re.search(r"^\*\*Offen\*\*: (.*)$", text, re.M).group(1)
    assert sorted(re.findall(r"(\d+\.\d+\.\d+) \(", offen)) == sorted(z[0] for z in zeilen if z[2] == "offen")


def test_grundschutz_bausteine():
    text = _abschnitt("9.2")
    uebersicht = {z[0].split("]")[0].lstrip("["): int(z[2]) for z in _zeilen(text, r"^\| \[[A-Z]")}
    assert set(uebersicht) == {"APP.3.1", "APP.4.3", "SYS.1.6", "ORP.4", "OPS.1.1.5", "CON.3"}
    abschnitte = re.split(r"^### ", text, flags=re.M)
    for baustein, n in uebersicht.items():
        teil = next(a for a in abschnitte if a.startswith(baustein + " "))
        zeilen = _zeilen(teil, r"^\| A\d+ ")
        assert len(zeilen) == n, baustein
        assert len({z[0].split()[0] for z in zeilen}) == n, f"{baustein}: doppelte Anforderung"
        for z in zeilen:
            assert len(z) == 4 and z[2] in UMSETZUNG and z[1], z
