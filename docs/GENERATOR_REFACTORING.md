# GEN-01: Vergleichsbasis und Vorgehen für Issue #80

Ziel von [Issue #80](https://github.com/diddip21/knx_to_openhab/issues/80) ist,
Geräteerkennung, Metadatenaufbereitung und Ausgabeaufbau nachvollziehbar zu
strukturieren. Bestehende Aufrufe, Konfigurationen und generierte Dateien bleiben
kompatibel. Die Vergleichsbasis wurde mit unverändertem Produktionscode von
`dev` vor dem Refactoring aufgezeichnet. `baseline_commit` in
`tests/fixtures/expected_output/generator_baseline.json` verweist auf den genauen Stand
des Generators. Die Baseline enthält die bewusst geänderte ETS-Metadatenauswertung aus
#90: Im MiniEdges-Fall bleibt die Schreibweise von Szenenlabels erhalten, und ignorierte
Gruppenadressen fehlen bereits in der Restadressliste.

## Bestehender Datenfluss

1. CLI und Web-Job laden ein ETS-Projekt oder einen Parser-JSON-Dump.
   `create_building()`, `get_addresses()` und `put_addresses_in_building()`
   erzeugen die Gebäudehierarchie und verknüpfen die Adressobjekte mit Räumen.
2. Beide Aufrufwege setzen `floors`, `all_addresses`, `GWIP`, `B_HOMEKIT`,
   `B_ALEXA` und `PRJ_NAME` im Generatormodul. Die Web-Job-Verarbeitung lädt
   Module vor dem Lauf neu und serialisiert die Generierung.
3. `gen_building()` durchläuft Etagen, Räume und je Raum die drei Phasen.
   Konfiguration und weitere Werte werden auch über Modulreferenzen gelesen.
   Raumadressen und `all_addresses` enthalten Referenzen auf dieselben Objekte;
   flache Kopien dürfen diese Beziehung beim Umbau nicht versehentlich ändern.
4. Die Funktion baut gleichzeitig Legacy-Strings und ein YAML-Modell auf.
   Ohne `include_yaml_model` liefert sie `(items, sitemap, things)`, mit dem
   Schalter zusätzlich das Modell als vierten Rückgabewert.
5. `main(configuration=...)` prüft verbleibende Adressen und ruft den Export auf.
   Es liefert weiterhin `things` und `yaml_model` im Ergebnisdict. Web-Jobs
   verwenden dieses Ergebnis für weitere Auswertung und Staging.

| Zustand | Bedeutung und Verbraucher |
| --- | --- |
| `all_addresses` | Veränderliche Liste der noch verfügbaren Adressen; Adresssuche und Restadressdiagnose |
| `used_addresses` | Warteschlange verbrauchter Adressen; wird nach einer verarbeiteten Adresse geleert und aus `all_addresses` entfernt |
| `equipments` | Bereits erzeugte Equipment-Gruppen; beeinflusst Gruppierung und HomeKit-Zuordnung späterer Items |
| `export_to_influx` | Itemnamen in Generierungsreihenfolge; Persistence-Export |
| `FENSTERKONTAKTE` | Itemnamen und Beschriftungen; Fensterregel-Export |
| `partial_dimmers`, `partial_unknowns` | Unvollständige Erkennungen; optionaler JSON-Bericht |
| Lokaler HomeKit-Zähler | Vergabe je Zubehörwurzel und Kapazitätsprüfung; nicht je Gruppencharakteristik |

Die drei Phasen sind nicht drei unabhängige Filter:

- `run == 0`: zusammengesetzte Komponenten wie Dimmer, Rollläden und Heizung.
- `run == 1`: Schaltprüfung für noch verfügbare Adressen.
- `run == 2`: weiterhin Schaltprüfung, anschließend allgemeine DPT-Zuordnung,
  Fensterkontakte und Szenen.

`continue`-Pfade, die Entfernung verbrauchter Adressen und die Reihenfolge der
Equipment-/Metadatenvergabe gehören zum zu bewahrenden Verhalten. Die alte
Kommentarbeschreibung von zwei Durchläufen ist keine verlässliche Spezifikation.

## Reproduzierbare Absicherung

`tests/test_generator_baseline.py` startet jeden Fall in einem frischen Prozess.
Dadurch werden Importzustand und frühere Tests nicht mit eingefroren. Verwendet
werden die versionierte `config.json`, die echten Normalisierungs-, Parser-,
Generierungs- und Exportfunktionen sowie Kopien der echten Templates. Nur die
Host-Pfaderkennung über `openhab-cli` wird beim Import deaktiviert. Konfiguration,
Arbeitsverzeichnis und sämtliche Ausgaben liegen in temporären Verzeichnissen;
private Persistence-Ergänzungen und installierte Konfigurationen werden nicht gelesen.

Die Matrix enthält Charne, UploadJson und Mini sowie zwei Varianten von Mini:

- `MiniEdges`: Beschreibungstags, Persistence, Fensterkontakt, Szene,
  HomeKit/Alexa sowie ignorierte und nicht unterstützte Adressen.
- `MiniIncomplete`: Dimmer ohne erreichbare Statusadresse und dessen Bericht.

Alle fünf Fälle laufen in `legacy` und `yaml`. Zusätzlich werden beide Modi über
die echte CLI mit `--readDump` und die fehlenden optionalen HomeKit-Schlüssel
geprüft. Vorhandene HomeKit-/YAML-Tests bleiben für weitere Konfigurationsvarianten
zuständig. Der Web-Job-Pfad wird durch die bestehenden Job- und UI-Tests abgedeckt;
die neue Prozesshülle ist kein Ersatz für diese Prüfungen.

`tests/fixtures/expected_output/generator_baseline.json` enthält SHA-256-Werte
für **alle** erzeugten Dateien und einen separaten Zustandsschnappschuss für
Restadressen, verbrauchte Adressen und Export-/Berichtslisten. Zusätzliche oder
fehlende Dateien sowie fehlende Referenzen führen zu Fehlern. Neue vollständige
Ausgaben der großen Projekte werden nicht ins Repository übernommen.

Textdateien werden derzeit mit nativen Zeilenenden geschrieben. Beim einmaligen
Aufzeichnen werden deshalb LF- und CRLF-Referenzen abgeleitet. Im Test werden
die tatsächlich erzeugten Bytes **unverändert** gegen die Plattformreferenz
geprüft: Auch geänderte Leerzeichen, Reihenfolgen oder Zeilenenden schlagen fehl.
Die bestehende Golden-Prüfung passt ausschließlich die Referenz an native
Zeilenenden an, um Git-Checkout-Konvertierungen zu berücksichtigen.

```bash
pytest -q tests/test_generator_baseline.py tests/integration/test_output_validation.py

# Einen Fall für die lokale Untersuchung erzeugen; Ziel darf noch nicht existieren:
python scripts/capture_generator_baseline.py capture MiniEdges yaml /tmp/knx-baseline-inspect

# Einmaliges Aufzeichnen VOR einem Umbau; überschreibt keine vorhandene Datei:
python scripts/capture_generator_baseline.py freeze /tmp/generator-baseline-candidate.json
```

Beim Refactoring wird die bestehende Referenz nicht neu eingefroren. Bei einer
bewussten späteren Funktionsänderung müssen Referenzänderung und Begründung
separat geprüft werden. `scripts/regenerate_golden.py` aktualisiert diese neue
Referenz absichtlich nicht. Vollständige lokale Ausgaben können Projektdaten
enthalten und gehören nicht in öffentliche PR-Anhänge.

## Benannte Generierungsschritte

Das Refactoring wird in getrennten Commits geprüft: zuerst die unveränderten
Adress-/Kommunikationsobjekt-Helfer und die Etagen-/Raumpräsentation, danach der
Generierungsablauf. `gen_building()` erzeugt den Ausgabezustand, durchläuft die
Etagen in ihrer bisherigen Reihenfolge und liefert dasselbe Drei-/Vierertupel.

| Schritt | Verantwortung und Zustandsübergabe |
| --- | --- |
| `_generate_floor`, `_generate_room` | Legacy-Gruppen und strukturierte Raum-/Etagenobjekte; die drei Phasen bleiben innerhalb jedes Raums |
| `_generate_address` | Prüft Verfügbarkeit/Ignore, bereitet Namen vor und steuert Erkennung → Metadaten → Ausgabe → Verbrauch |
| `_recognize_composite` | Nur Phase 0: Dimmer, Rollläden/Jalousien und Heizung in derselben Priorität |
| `_recognize_dimmer`, `_recognize_shutter`, `_recognize_heating` | Bestehende CO-/GA-Zuordnung, Kanalfragmente, Geräte-Metadaten und Partial-Berichte |
| `_recognize_switch` | Schalterprüfung in Phase 1 **und** Phase 2, einschließlich Statuskopplung |
| `_map_single_datapoint` | Nur Phase 2: allgemeine DPT-Mappings, Fensterkontakt-Liste und Szenenoptionen |
| `_apply_device_metadata`, `_prepare_item_presentation` | Geräte-Overrides vor Beschreibungstags; unveränderte Label-/Icon-Aufbereitung |
| `_emit_channel`, `_emit_equipment`, `_apply_integrations`, `_emit_item_and_widget` | Legacy und strukturiertes Modell gemeinsam fortschreiben; Equipment-Wiederverwendung und HomeKit-Zuteilung erhalten |
| `_consume_used_addresses` | Die gemeinsame Warteschlange unverändert als LIFO leeren und dieselben Adressobjekte aus `all_addresses` entfernen |

`_GenerationOutput` enthält ausschließlich den bisherigen lokalen Ausgabezustand
und den HomeKit-Zähler eines Aufrufs. `_RoomOutput` reicht Raumname, Widget und
Sitemap-Text weiter. `_AddressGeneration` macht die zuvor zahlreichen lokalen
Werte zwischen Geräteerkennung, Metadaten und Emission explizit. Die drei kleinen
internen Dataclasses verwenden nur die Standardbibliothek.

Adress-, Raum- und Etagenobjekte werden als dieselben Referenzen weitergereicht;
es gibt keine Kopien des Gebäude-/Adressgraphen. Die bestehenden globalen Listen
und `equipments` bleiben absichtlich unverändert. Damit bleibt die API weiterhin
nicht reentrant; dieses Refactoring führt keine Nebenläufigkeit ein.

Ein fehlendes erforderliches CO liefert aus der Erkennung `False`; der Aufrufer
kehrt für diese Adresse sofort zurück. Das entspricht dem bisherigen `continue`
und überspringt wie bisher auch die spätere Verbrauchsbereinigung. Andere Pfade
führen die Bereinigung unverändert nach Metadaten/Ausgabe aus. HomeKit zählt
weiterhin Zubehörwurzeln, nicht einzelne Gruppencharakteristiken.

Für abgeschlossene Refactoring-Schritte laufen fokussierte Tests, vollständiger
Ausgabevergleich und Core-Suite. Vor Abnahme zusätzlich Black, isort, flake8,
mypy, relevante UI-Tests und `git diff --check`. Linux-CI bleibt für POSIX- und
Systemtests maßgeblich; Windows kann diese Suite nicht vollständig einsammeln.

PRs gehen gegen `dev`. Der Test-PR schließt #80 nicht: Erst die nachvollziehbare
Strukturierung bei erhaltener Kompatibilität, erfolgreiche Prüfungen und
abgearbeitete Review-Funde erfüllen das Issue. Funktionale Fehlerkorrekturen,
geänderte Defaults, neue Abhängigkeiten und Parallelisierbarkeit bleiben separate
Arbeiten.
