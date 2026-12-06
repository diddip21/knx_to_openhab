# ETS-Eingaben und Metadaten – Vertrag 1

Stand: Umsetzung von #90 auf Basis von `dev`/`6663866`. Diese Matrix beschreibt
die tatsächlich ausgewerteten Felder. Sie ist kein Inventar aller Parserdaten
und kein Versprechen für sämtliche Hersteller oder ETS-Versionen.

## Quellen und Nachweisgrenzen

- [KNX Project Schema 23, ETS 6.2, S. 34, 55, 60–61](https://support.knx.org/hc/en-us/article_attachments/17389755651474):
  `ProjectInformation.Comment`, `Space.Name/Description`,
  `GroupAddress.Name/Description/Comment/DatapointType` und Gruppenbereiche.
- [ETS6-Projektdetails](https://support.knx.org/hc/en-us/articles/360018505159-Details):
  Projektname und formatierbare Projektbeschreibung im Tab **Details**.
  [Projektassistent](https://support.knx.org/hc/en-us/articles/360007432720-Project-Wizard)
  nennt einen Projektkommentar bei der Erstellung.
- [ETS-Eigenschaften](https://support.knx.org/hc/en-us/articles/360007506440-Properties-Container):
  Objekt auswählen/doppelklicken; **Einstellungen** enthält Name/Beschreibung,
  **Kommentar** enthält längere Notizen. Übersetzungen/Positionen können abweichen.
- [openHAB-Icons](https://www.openhab.org/docs/configuration/items#icons):
  Klassische Namen sowie Quellen wie `material:favorite` und `if:mdi:lightbulb`.
- [Projekt-Export](https://support.knx.org/hc/en-us/articles/360020990259-Project-export):
  Projektkachel oder lokale Projektliste → Export als `.knxproj`.

Die UI-Bezeichnungen sind anhand der offiziellen Hilfe beschrieben. Die
Zuordnung der ETS6-Projektbeschreibung zum XML-Kommentar folgt aus diesen
Quellen; sie wurde hier **nicht interaktiv mit einem eigenen ETS-Export**
nachgestellt. Automatisierte Nachweise verwenden vollständig synthetische,
parserfähige ETS5-/ETS6-Container, einschließlich Passwortschutz, sowie Dumps.
Die Änderung öffnet keine Projekte in ETS und behauptet keine Geräteschaltung.

## Eingabematrix

| Eingabeort / Parserfeld | Syntax und Default | Bereich / Priorität / Ausgabe | Code und Tests |
| --- | --- | --- | --- |
| Projekt → Kommentar/Beschreibung; `ProjectInformation.Comment` → `info.comment` | `homekit=true;alexa=false`, alternativ bloße Tokens. Fehlend: beide aus. RTF wird in Text umgewandelt. | Ganze Tokens; HomeKit und Alexa unabhängig. Explizites `general.homekit_enabled` überschreibt HomeKit nach der Erkennung. | `ets_project_import.read_project_comment`, `knxproject_to_openhab.parse_knx_project`, `is_*_enabled`, `resolve_homekit_mode`; `test_ets_metadata_contract`, `test_homekit_override`, Katalog T03 |
| Gebäude → `locations.*.name`, `.type`, `.spaces` | Building/BuildingPart mit Etagen/Räumen; Gebäude mit direktem Raum wird als Etage behandelt. | Name des ersten Gebäudes wird Projekt-/Base-Label; keine Interpretation von Tags in Gebäudebeschreibungen. Mehrgebäude-Vertrag: #142. | `create_building`, `find_floors`; `test_business_logic`, Integration, T01/T06, HTTP-Sequenztest |
| Etage → `name`, `description` | Kürzel z. B. `=EG`; Beschreibungsfallback ist der Name. | IDs über bestehende Regex/Präfixe; `FloorNameAsItIs` und `FloorNameFromDescription` bleiben erhalten. Beschreibungstags überschreiben unterstützte Anzeigenfelder, keine IDs. | `get_floor_name`, `generate_floor_configuration`; `test_floor_and_room_tags_share_the_same_contract`, Integration |
| Raum → `name`, `description`, `usage_text`, `devices` | Z. B. `=EG +RM1 Küche`; Beschreibung fällt auf ausgeschriebenen Namen, Nutzungstext, Name zurück. | Bestehende Namens-/Beschreibungsoptionen; Geräte helfen bei der Zuordnung. Semantik standardmäßig Room plus Raumname, falls vorhanden. | `get_room_name`, `create_building`, `generate_room_configuration`; T06, `test_short_only_room_name_has_identical_legacy_and_yaml_tags`, Metadatenvertrag |
| GA → `name`, `address`, `group_ranges` | Kürzel `=EG +RM1`, Funktionsnamen passend zu `defines`; zweistufige oder dreistufige gültige GA. | Name bildet IDs und Geräteerkennung; Bereichsnamen liefern Etagenfallback. Zentrale Funktionen und Meldesensoren anhand konfigurierter Präfixe. | `get_addresses`, `find_floor_in_address`, `check_is_*`; T01/T06, GA-Grenztests, `test_group_range_and_configured_keyword_sources` |
| GA → `description` | Semikolon-Tags, unten beschrieben; leer: bestehende Defaults. | Werte erhalten Schreibweise. Tags gelten am erzeugten Haupt-Item. Tags konsumierter Rückmelde-/Neben-GAs werden nicht auf das Haupt-Item übertragen. `ignore` wird bereits vor dem Paaren ausgewertet. | `ets_metadata`, `gen_building`; T03, Metadatenvertrag |
| GA → `comment` | Nur das ganze Token `ignore`; Freitext ohne Effekt. | Zusätzlich zur Beschreibung unterstützter Ignore-Eingabeort; weder `influx` noch andere Beschreibungstags werden im Kommentar gelesen. | `should_ignore_address`; `test_comment_ignore_is_an_exact_tag` |
| GA → `dpt`, `communication_object_ids` | Expliziter DPT; fehlender DPT oder keine CO-Verknüpfung: GA ausgelassen. | `format_datapoint_type` erzeugt Generatorformat `DPST-…`/`DPT-…`; vorhandene DPT-0-Behandlung bleibt erhalten. Unbekannte Typen erzeugen kein Item. | `get_addresses`, `format_datapoint_type`; T02/T05, `test_zero_dpt_subtype_is_preserved`, `test_unknown_dpt_is_omitted_without_losing_supported_siblings` |
| CO → `function_text`, `flags`, `channel`, `text`, `group_address_links`, Gerät | Konfigurierte normalisierte Funktionssuffixe; Lese-/Schreib-/Sendeflags. | Erkennung und Zusammenführung über CO-Zusammenhang; Kanal, sonst Text, helfen bei der Gruppierung. Reihenfolge: 0 Dimmer/Jalousie/Heizung, 1 Schalter, 2 übrige DPTs. | `extract_communication_objects`, `get_co_by_functiontext`, `get_address_from_dco_enhanced`; T02, `test_rollershutter_homekit_extents`, `test_things_completeness_matrix` |
| Gerät → `hardware_name`, `description` | Gateway-Hardwarename aus Konfiguration, erste IPv4-ähnliche Adresse in Beschreibung. | `devices.gateway.ip_address` hat Vorrang; ohne IP Router-Modus. Kein IPv6-Autodetektionsversprechen aus der Beschreibung. Verteilergeräte beeinflussen Raumheuristik. | `detect_gateway_ip`, `get_gateway_ip`, `get_distribution_board_devices`; Gateway-/Preview-Tests |
| `config.json` → `datapoint_mappings` | Item-Typ, Icon, Semantik, GA-Präfix, freie Metadaten, HomeKit/Alexa. | Grundlage des DPT-Fallbacks in Durchlauf 2; Integrationsfelder nur bei aktivem Schalter. Bestehende Sonderbehandlung für Solltemperatur/HVAC/Szenen bleibt erhalten. | `gen_building`; T02/T03/T05, `test_metadata_priority_and_disabled_integrations`, YAML-Tests |
| `defines.*.change_metadata` | Namensabhängige Überschreibungen für Semantik, Icon, Equipment und HomeKit/Alexa. | Nach Geräte-/DPT-Erkennung; mehrere passende Regeln wirken in Konfigurationsreihenfolge. Beschreibung kann anschließend Name/Icon/Semantik/Synonyme ändern. | `gen_building`; Metadatenprioritätstest, Lamellen-/Thermostat-Tests |
| `general.homekit_*` | Bestehender Override, Extents standardmäßig true, Stop-Optionen unabhängig false. | Kein neuer Key. Wirkt auf HomeKit-Equipment/Items, keine Änderung der KNX-Adressen oder Alexa-Aktivierung. | `resolve_homekit_mode`, `general_bool`; `test_homekit_override`, `test_rollershutter_homekit_extents`, UI HomeKit |

Testnamen beziehen sich auf `tests/`. Die Matrix ordnet absichtlich Pfade statt
jedes einzelne DPT-/Geräteprodukt zu. Vorhandene Kataloge und feste Sollmodelle
bleiben die Referenz für normale Gerätevarianten.

## Gemeinsame Syntax

Semikolon trennt Tokens. Schlüssel und Flags werden ohne Beachtung der
Groß-/Kleinschreibung gelesen; äußerer Leerraum wird entfernt. Nutzwerte bleiben
erhalten. Freitext und unbekannte Tokens bleiben ohne Wirkung. `location` ist
**nicht unterstützt** und beeinflusst weder GA-Struktur noch Gruppenzuordnung.

Projektflags erlauben `true/false`, `yes/no`, `t/f`, `1/0`; ein bloßes
`homekit`/`alexa` entspricht true. Doppelte gleiche Angaben sind zulässig.
Widersprüche und unbekannte/leere Werte bekannter Flags sind Eingabefehler.
`kein HomeKit`, `alexa_backup` und `homekit=t.r.u.e` sind keine Aktivierungssyntax.
Auch bei gesetztem HomeKit-Override wird ein fehlerhafter Kommentar diagnostiziert.

| Tag | Unterstützte Ebene | Wirkung / Default |
| --- | --- | --- |
| `name=…` | Etage, Raum, GA-Haupt-Item | Anzeige in Item und Sitemap; ID bleibt erhalten. Ohne Tag bisheriger Name. |
| `icon=…` | Etage, Raum, GA-Haupt-Item | Iconname aus Buchstaben, Ziffern, `_`, `-`, `.`, `:`; sonst bisheriges Icon. |
| `semantic=Control,Water` | Etage, Raum, GA-Haupt-Item | Ersetzt semantische Tags; kanonische Schreibweise selbst angeben. |
| `synonyms=Wasser,Pumpe` | Etage, Raum, GA-Haupt-Item | Metadatum `synonyms="Wasser, Pumpe"`; ohne Tag keine Synonyme. |
| `debug` | Raum, GA-Haupt-Item | Sitemap sichtbar bei `extended_view==ON`. An einer Etage ohne Sichtbarkeitseffekt. |
| `ignore` | GA-Kommentar und GA-Beschreibung | GA schon vor der Geräte-/Statuskopplung ausschließen. |
| `influx` | GA-Beschreibung am Haupt-Item | Ein Eintrag für das erzeugte Item in `influxdb.persist`; keine Teilstringerkennung. |
| `1='Cooking',2='TV'` | Szenen-GA mit konfiguriertem Szenen-DPT | Auswahllabels; Eingaben 1–64 werden zu 0–63 umgesetzt. |

Wiederholte Flags sind idempotent. Bei doppelten Werttags gilt der letzte Wert mit
Warnung. Leere bekannte Werttags, leere Listenwerte und `debug=false` sind Fehler.
Werte mit doppelten Anführungszeichen, Backslash oder Zeilenumbruch werden
abgewiesen: Die bestehende Legacy-/YAML-Fragmentkonvertierung kann diese nicht
verlustfrei darstellen. Semikolon ist immer ein Trenner, kein quotierbarer Wert.
Kommas trennen Synonyme, Semantik und Szenenoptionen; in `name=…` sind sie erlaubt.
Szenenlabels erlauben keine Options-Trenner `,`, `=`, `;` oder Apostrophe im Label;
die optionalen äußeren einfachen Anführungszeichen gehören zur Syntax.

Ohne Szenenmapping bleibt die bestehende Auslassung der Szenen-GA erhalten,
jetzt mit einer Warnung im Job-/CLI-Log. Ungültige Nummern, doppelte Nummern und
leere Labels brechen die Generierung mit einer verständlichen Fehlermeldung ab.

## Prioritäten und Zustandsgrenzen

1. ETS-Struktur, Namen und CO-Verknüpfungen bestimmen Platzierung und Gerätepfad.
2. Der Gerätepfad beziehungsweise DPT-Fallback liefert Typ, Icon und Metadaten.
3. Passende `change_metadata`-Regeln überschreiben ihre jeweils benannten Felder.
4. Beschreibungstags überschreiben anschließend nur ihre unterstützten Felder.
   Sie ändern weder Item-Typ noch IDs, Kanaladressen oder Integrationsschalter.
5. HomeKit-/Alexa-Felder werden nur bei aktivierter Integration angefügt.

Freie `datapoint_mappings.*.metadata` sind weiterhin eine manuell konfigurierte
Legacy-Metadatenzeichenfolge. Wer dort selbst `homekit`/`alexa` einträgt, umgeht
die separaten Integrationsfelder; das ist keine vom Generator erzeugte Aktivierung.

CLI-Aufrufe laufen in frischen Prozessen. Der Web-Job lädt Konfiguration und
Generator-/Lesermodule vor jedem Auftrag neu. Der HTTP-Sequenztest prüft
A → A → B → A mit anderen Projektflags, Namen, Override und Persistence in beiden
Formaten sowie die Vorschau. Die interne Funktion `gen_building()` verbraucht
weiterhin veränderliche Modulvariablen und ist keine allgemein reentrante API.

## Beispiele und zugehörige Nachweise

Projektkommentar: `homekit=true;alexa=false`. Ein Archiv mit diesem Standardattribut
liefert HomeKit-Metadaten, keine automatisch erzeugten Alexa-Metadaten; ein
expliziter HomeKit-Override false unterdrückt HomeKit.

GA-Beschreibung:

```text
name=Wohnzimmer;icon=pump;semantic=Control,Water;synonyms=Wasser,Pumpe;debug;influx
```

Das Item behält seine ID, erhält Label `Wohnzimmer`, Icon `pump`, Tags
`Control`/`Water`, Synonyme `Wasser, Pumpe`, eine Debug-Sitemap-Bedingung und genau
einen Persistence-Eintrag. Nachweis: `test_description_values_and_priority_are_preserved`,
`test_persistence_requires_an_exact_description_tag`, CLI- und HTTP-Tests.

Szenenbeschreibung:

```text
icon=movecontrol;1='Cooking',64='TV'
```

Ausgabe in `commandDescription` und Sitemap-Auswahl:
`0.0=Cooking,63.0=TV`. Der Status enthält zusätzlich den bisherigen NULL-Eintrag.
Nachweis: `test_scene_mapping_is_independent_of_other_tags` und T03/T05.

## Prüfen nach einer ETS-Änderung

1. Geänderte Objekte in ETS speichern und das Projekt erneut exportieren.
2. Das neue Archiv hochladen beziehungsweise der CLI mit `--file_path` übergeben;
   Passwort bei geschützten Projekten mitgeben. Ein alter Dump übernimmt keine
   späteren ETS-Änderungen.
3. Vorschau, Job-Log sowie Unknown-/Partial-/Completeness-Berichte prüfen.
4. Generierte Items/Things/Sitemap oder YAML, Persistence und Fensterregeln in
   der Staging-Vorschau kontrollieren. Erst anschließend deployen.
5. In openHAB das geladene Modell/Log prüfen. Erfolgreicher Export/Deploy allein
   belegt keine Hardwarewirkung.

Bei fehlender Integration zuerst Projektkommentar, gespeicherten Override und
aktuelles Exportdatum prüfen. Bei ausgelassenen GAs DPT, CO-Verknüpfung, Ignore
und Platzierung prüfen. Bei Szenenfehlern Nummern 1–64, eindeutige Nummern und
Label-Trenner kontrollieren. `influx` gehört in die **Beschreibung**, nicht in den
GA-Kommentar. Neu erkannte Fehler verhindern Export/Deployment des fehlerhaften Jobs.
