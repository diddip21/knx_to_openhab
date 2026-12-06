# Issue #90: Umsetzung und Nachweise

Basis: `dev` bei `6663866846f9909c7a7b4999a1e44c60ee677666`.

## Reihenfolge

1. Eingabevertrag und vorhandene Tests in `ETS_METADATA.md` zuordnen.
2. Regressionen für ganze Projektflag-Tokens, gültige Bool-Werte, Konflikte und
   `ProjectInformation.Comment` in echten parserfähigen Archiven ergänzen.
3. Gemeinsame, zustandsfreie Tagverarbeitung: Schlüssel normalisieren, Werte
   erhalten, Ignore/Influx exakt erkennen, Szenen separat validieren.
4. Produktive CLI-, Vorschau- und Jobpfade sowie Metadatenpriorität und
   aufeinanderfolgende Jobs prüfen. Bestehende Geräte-/Katalogtests anrechnen.
5. Anwenderdokumentation, Golden-Dateien, Core-/Katalogtests, relevante UI-Tests,
   Formatierung/Lint/Typprüfung und Diffprüfung abschließen.

Jeder bestätigte Fehler erhält zuerst eine Regression. Funktionale Änderungen
bleiben von #80/PR #148 und #142 getrennt. Bestehende IDs, Formate und
Konfigurationsschlüssel bleiben erhalten. `location` erhält keine neue Funktion.

## Entscheidungen

- Projektflags: ganze, getrimmte, nicht case-sensitive Tokens; gültige bestehende
  Bool-Schreibweisen bleiben erhalten. Ungültige bekannte Werte und widersprüchliche
  Wiederholungen melden einen Eingabefehler statt zufälliger Aktivierung.
- Beschreibungstags: Schlüssel nicht case-sensitive, Werte unverändert; identische
  Flags sind idempotent, doppelte Werttags verwenden den letzten Wert mit Warnung.
  Unbekannte Tags/Freitext bleiben ohne Effekt. Leere bekannte Werttags und nicht
  sicher in beiden Ausgabeformaten darstellbare Werte werden klar abgewiesen.
- Szenen: eigene numerische Zuordnungen; Eingabe 1–64, Ausgabe 0–63; ungültige oder
  doppelte Nummern sowie nicht darstellbare Labels werden vor Export abgewiesen.
  Ohne Mapping bleibt die bisherige Auslassung mit Warnung ausdrücklich dokumentiert.
- Der Drei-Durchlauf-Ablauf bleibt: 0 Dimmer/Jalousie/Heizung, 1 Schalter, 2 restliche
  DPT-Zuordnung. Beschreibung überschreibt nur ihre unterstützten Felder.

## Grenzen

Die KNX-Schemadokumentation belegt das XML-Attribut
`ProjectInformation.Comment`; die ETS6-Hilfe belegt die Projektbeschreibung unter
Projektdetails. Ein von uns interaktiv in ETS erzeugter Export liegt nicht vor.
Parserfähige synthetische Archive und öffentliche Primärquellen werden daher
ausdrücklich von einem realen ETS-Roundtrip und einem Hardwaretest unterschieden.

## Lokale Nachweise

- Vor Korrektur: 37 neue Prüffälle fehlgeschlagen, 12 bestanden.
- Nach Korrektur und Ergänzungen: 59 gezielte Vertrags-/CLI-/Archivtests bestanden.
- Generator/Katalog/YAML/Golden-Auswahl: 227 bestanden, 29 unter Windows
  übersprungen; die anschließende zusätzliche Keyword-Prüfung ist in den gezielten Tests enthalten.
- Golden-Dateien für Charne, UploadJson und Mini regeneriert: keine Byteänderung.
- T03: vier bestehende Sollmodelle unverändert, `unused_addresses` von 1 auf 0
  korrigiert (Ignore vor Paarung); neuer Archivfall verwendet das feste flags-11-Sollmodell.
- Black, isort, flake8, mypy mit Linux-Zielplattform und `git diff --check` erfolgreich.
- Vollständige lokale Core-Suite: Collection durch fehlende POSIX-Module
  `fcntl`/`pwd`/`grp` unter Windows verhindert.
- Acht relevante lokale Playwright-Fälle konnten ohne Chromium nicht starten.

## Pull Request

[PR #149 gegen dev](https://github.com/diddip21/knx_to_openhab/pull/149) enthält
Umsetzung, Regressionen und Dokumentation. Linux-Core, HTTP-Sequenzen, Browser
und echte openHAB-Abnahme werden durch die vorhandenen Workflows geprüft;
Ergebnisse werden nach deren Abschluss im PR und Issue #90 ergänzt.

Die verbleibende ETS-Nachweisgrenze steht oben ausdrücklich fest. Review und
Merge sind gesonderte Schritte; Issue #90 bleibt zunächst offen.
