"""Uploads und hochgeladene Dateien gegen Dienstverweigerung (Web #11): harte Obergrenze beim Lesen des Rumpfs (auch
ohne Längenangabe), Lesen vor der Datenbank-Transaktion, GeoPackage nur mit echten Tabellen und Zeitlimit."""
import sqlite3
import time

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient

from pachtserver import raeumliche_abfrage as ra
from pachtserver import rumpf, schreiben


@pytest.fixture
def app():
    reihenfolge = []
    app = FastAPI()

    def transaktion():
        reihenfolge.append("db")
        return "t"

    @app.post("/hoch")
    def hoch(inhalt: bytes = Depends(rumpf.bis(0.001)), t: str = Depends(transaktion)):
        return {"laenge": len(inhalt)}

    app.state.reihenfolge = reihenfolge
    return app


def test_rumpf_mit_obergrenze(app):
    c = TestClient(app)
    assert c.post("/hoch", content=b"x" * 1000).json() == {"laenge": 1000}
    assert app.state.reihenfolge == ["db"]
    assert c.post("/hoch", content=b"x" * 2000).status_code == 413
    # ohne Längenangabe (Chunked-Encoding): gezählt wird, was ankommt – die Transaktion beginnt gar nicht erst
    app.state.reihenfolge.clear()
    r = c.post("/hoch", content=(b"x" * 512 for _ in range(10)))
    assert r.status_code == 413 and "0.001 MB" in r.json()["detail"]
    assert app.state.reihenfolge == []
    assert c.post("/hoch", content=b"x", headers={"Content-Length": "abc"}).status_code in (400, 413)


def _gpkg(pfad, mit_sicht: bool):
    con = sqlite3.connect(pfad)
    con.executescript("""
        CREATE TABLE gpkg_spatial_ref_sys (srs_id INTEGER PRIMARY KEY, organization TEXT, organization_coordsys_id INTEGER);
        INSERT INTO gpkg_spatial_ref_sys VALUES (25832, 'EPSG', 25832);
        CREATE TABLE gpkg_geometry_columns (table_name TEXT, column_name TEXT, srs_id INTEGER);
        CREATE TABLE gebiete (id INTEGER PRIMARY KEY, geom BLOB, name TEXT);
        INSERT INTO gpkg_geometry_columns VALUES ('gebiete', 'geom', 25832);
    """)
    if mit_sicht:
        con.executescript("""
            CREATE VIEW endlos AS WITH RECURSIVE z(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM z) SELECT n AS geom FROM z;
            INSERT INTO gpkg_geometry_columns VALUES ('endlos', 'geom', 25832);
            CREATE VIEW gpkg_extra AS WITH RECURSIVE z(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM z) SELECT n FROM z;
        """)
    con.commit()
    con.close()
    return pfad.read_bytes()


def test_gpkg_nur_echte_tabellen(tmp_path):
    daten = _gpkg(tmp_path / "a.gpkg", mit_sicht=True)
    anfang = time.monotonic()
    ebenen = ra._gpkg_ebenen(daten)
    assert [e.name for e in ebenen] == ["gebiete"], "die Sicht „endlos“ wird nicht gelesen"
    assert time.monotonic() - anfang < 5


def test_gpkg_mit_zeitlimit(tmp_path, monkeypatch):
    """Ist schon das Verzeichnis der Geometriespalten eine endlose Sicht, bricht das Zeitlimit ab."""
    pfad = tmp_path / "b.gpkg"
    con = sqlite3.connect(pfad)
    con.executescript("""
        CREATE TABLE gpkg_spatial_ref_sys (srs_id INTEGER PRIMARY KEY, organization TEXT, organization_coordsys_id INTEGER);
        CREATE VIEW gpkg_geometry_columns AS WITH RECURSIVE z(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM z)
            SELECT 'x' || n AS table_name, 'geom' AS column_name, 0 AS srs_id FROM z WHERE n < 0;
    """)
    con.commit()
    con.close()
    monkeypatch.setattr(ra, "GPKG_FRIST_S", 0.5)
    anfang = time.monotonic()
    with pytest.raises(schreiben.Unzulaessig, match="angemessener Zeit"):
        ra._gpkg_ebenen(pfad.read_bytes())
    assert time.monotonic() - anfang < 5
