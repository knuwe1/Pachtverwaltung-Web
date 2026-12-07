// Leser für das Paketformat des Außendienst-Pakets (#398, server/pachtserver/aussendienst.py): „PACHTPAKET1\n“, dann
// Datensätze aus 4 Byte Kopflänge (big endian), Kopf-JSON {n, t, l} und l Byte Inhalt; zuletzt {n: "ende"}.
// Der Leser nimmt die Blöcke stückweise an, damit nie das ganze Paket im Speicher liegt.

export type Satz = { name: string; typ: string; daten: Uint8Array };

const MAGIE = new TextEncoder().encode('PACHTPAKET1\n');

export class PaketLeser {
  private puffer = new Uint8Array(0);
  private magieGeprueft = false;
  fertig = false;

  /** Nimmt den nächsten Block an und liefert alle Datensätze, die damit vollständig sind. */
  weiter(block: Uint8Array): Satz[] {
    if (this.fertig) throw new Error('Das Paket hat nach seinem Ende noch Daten.');
    const neu = new Uint8Array(this.puffer.length + block.length);
    neu.set(this.puffer);
    neu.set(block, this.puffer.length);
    this.puffer = neu;
    const saetze: Satz[] = [];
    let pos = 0;
    if (!this.magieGeprueft) {
      if (this.puffer.length < MAGIE.length) return saetze;
      if (!MAGIE.every((b, i) => this.puffer[i] === b)) throw new Error('Das ist kein Außendienst-Paket.');
      this.magieGeprueft = true;
      pos = MAGIE.length;
    }
    const sicht = new DataView(this.puffer.buffer, this.puffer.byteOffset, this.puffer.byteLength);
    while (pos + 4 <= this.puffer.length) {
      const kopfLaenge = sicht.getUint32(pos);
      if (pos + 4 + kopfLaenge > this.puffer.length) break;
      const kopf = JSON.parse(new TextDecoder().decode(this.puffer.subarray(pos + 4, pos + 4 + kopfLaenge))) as
        { n: string; t?: string; l?: number };
      if (kopf.n === 'ende') {
        this.fertig = true;
        pos += 4 + kopfLaenge;
        break;
      }
      const ende = pos + 4 + kopfLaenge + (kopf.l ?? 0);
      if (ende > this.puffer.length) break;
      saetze.push({ name: kopf.n, typ: kopf.t ?? '', daten: this.puffer.slice(pos + 4 + kopfLaenge, ende) });
      pos = ende;
    }
    this.puffer = this.puffer.slice(pos);
    return saetze;
  }
}
