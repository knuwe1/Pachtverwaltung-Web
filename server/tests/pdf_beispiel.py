"""Kleines, gültiges PDF mit Textebene für Tests (Volltextsuche, #308) – ohne zusätzliche Bibliothek."""


def pdf_mit_text(zeilen: list[str]) -> bytes:
    inhalt = "BT /F1 12 Tf 50 750 Td 14 TL " + " ".join(
        "(" + z.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ") '" for z in zeilen) + " ET"
    roh = inhalt.encode("latin-1")
    objekte = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(roh)).encode() + b" >>\nstream\n" + roh + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    aus = bytearray(b"%PDF-1.4\n")
    versatz = []
    for i, o in enumerate(objekte, start=1):
        versatz.append(len(aus))
        aus += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(aus)
    aus += f"xref\n0 {len(objekte) + 1}\n0000000000 65535 f \n".encode()
    aus += b"".join(f"{v:010d} 00000 n \n".encode() for v in versatz)
    aus += f"trailer\n<< /Size {len(objekte) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(aus)


VERTRAG_MUSTERSTADT = [
    "Landpachtvertrag",
    "Vertrags-Nr.: LP-2026-777",
    "Az.: 23.4-9001/2026",
    "",
    "zwischen",
    "der Stadt Musterstadt, vertreten durch den Buergermeister,",
    "Rathausplatz 1, 48143 Musterstadt",
    "- nachstehend \x84Verpaechter\x93 genannt -",
    "",
    "und",
    "",
    "Herrn Paul Probe",
    "Feldweg 3",
    "48143 Musterstadt",
    "- nachstehend \x84Paechter\x93 genannt -",
    "",
    "\xa7 1 Pachtgegenstand",
    "Verpachtet wird folgendes Grundstueck der Gemarkung Musterstadt-Nord, Flur 3:",
    "Flurstueck Nr. 104 mit 0,2000 ha",
    "Die Flaeche wird als Ackerland genutzt.",
    "",
    "\xa7 2 Pachtzeit",
    "Das Pachtverhaeltnis beginnt am 01.10.2026 und endet am 30.09.2032.",
    "Die Kuendigungsfrist betraegt sechs Monate zum Ende des Pachtjahres.",
    "",
    "\xa7 3 Pachtzins",
    "Der Pachtzins betraegt jaehrlich 250,00 EUR.",
    "",
    "Musterstadt, den 15.09.2026",
]


def bild_pdf(text_pdf: bytes, dpi: int = 200) -> bytes:
    """Dasselbe Dokument als reines Bild (ohne Textebene) – wie ein Scan; für die Texterkennung."""
    import io

    import pypdfium2 as pdfium

    quelle = pdfium.PdfDocument(text_pdf)
    ziel = pdfium.PdfDocument.new()
    for seite in quelle:
        breite, hoehe = seite.get_size()
        bitmap = seite.render(scale=dpi / 72, grayscale=True)
        neu = ziel.new_page(breite, hoehe)
        bild = pdfium.PdfImage.new(ziel)
        bild.set_bitmap(bitmap)
        bild.set_matrix(pdfium.PdfMatrix().scale(breite, hoehe))
        neu.insert_obj(bild)
        neu.gen_content()
    puffer = io.BytesIO()
    ziel.save(puffer)
    return puffer.getvalue()
