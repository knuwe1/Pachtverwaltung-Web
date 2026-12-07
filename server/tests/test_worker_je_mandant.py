"""Worker je Kommune (#11, #48): eigener Thread je Kommune, Auswahl über PACHT_WORKER_MANDANTEN / _AUSSER."""
import threading
import time
from types import SimpleNamespace

from pachtserver import worker as worker_modul
from pachtserver.worker import Worker


class Verzeichnis:
    def __init__(self, *kennungen):
        self.mandanten = {k: SimpleNamespace(kennung=k, einstellungen={}) for k in kennungen}

    def alle(self, frisch=False):
        return dict(self.mandanten)

    def mandant(self, kennung):
        return self.mandanten.get(kennung)


def test_auswahl_der_kommunen():
    assert worker_modul.liste(" gross, , klein ") == frozenset({"gross", "klein"})
    v = Verzeichnis("gross", "klein", "mittel")
    assert [m.kennung for m in Worker(v, nur=frozenset({"gross"}))._mandanten()] == ["gross"]
    assert {m.kennung for m in Worker(v, ausser=frozenset({"gross"}))._mandanten()} == {"klein", "mittel"}
    assert len(Worker(v)._mandanten()) == 3


def test_langer_auftrag_haelt_andere_kommunen_nicht_auf():
    v = Verzeichnis("gross", "klein")
    w = Worker(v, name="test")
    frei, schritte = threading.Event(), {"gross": 0, "klein": 0}

    def schritt(m):
        schritte[m.kennung] += 1
        if m.kennung == "gross":
            frei.wait(10)  # ein langer Auftrag
        return True

    w.schritt = schritt
    threading.Thread(target=w.laufen, kwargs={"pause_s": 0.01, "pruefen_s": 0.05}, daemon=True).start()
    time.sleep(0.5)
    try:
        assert schritte["gross"] == 1  # hängt noch im ersten Auftrag
        assert schritte["klein"] > 5   # die andere Kommune arbeitet weiter
        # entfernte Kommune: ihr Thread endet, neue Kommune bekommt einen
        del v.mandanten["klein"]
        v.mandanten["neu"] = SimpleNamespace(kennung="neu", einstellungen={})
        schritte["neu"] = 0
        time.sleep(0.3)
        stand = schritte["klein"]
        time.sleep(0.2)
        assert schritte["klein"] == stand and schritte["neu"] > 0
        assert not any(t.name == "worker-klein" for t in threading.enumerate())
    finally:
        frei.set()
