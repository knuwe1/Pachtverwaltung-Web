"""Gemeinsame Vorgaben der Server-Tests.

Ohne PACHT_UMGEBUNG gilt im Server „betrieb“ (#7) – dann gibt es z. B. den Testauftrag „probelauf“ nicht. Die Tests
laufen deshalb in der Umgebung „test“ (`make web-test` setzt sie auch im Demo-Container, der sonst „entwicklung“ hat). Das muss vor
dem ersten Import von pachtserver geschehen: Die Aufträge registrieren sich beim Import.
"""
import os

os.environ.setdefault("PACHT_UMGEBUNG", "test")
