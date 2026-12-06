# T11: Mehrere Gebäude (#142)

Vollständig erfundene parserfähige XML/ZIP-Dateien, kein tatsächlicher ETS-Export.
Reproduzierbar durch `tests.fixtures.multibuilding.project_archive()`.

`project.knxproj` enthält Haus A und Haus B, je eine Etage `=EG`, einen Raum
`+RM1`, ein Gerät sowie Schalter- und Temperatur-GA (insgesamt zwei Geräte,
vier COs und vier GAs). Anzeigenamen und Kürzel sind absichtlich gleich; die
physischen Gerätezuordnungen und GA-IDs sind verschieden. `project.json` ist die
Parserreferenz ohne umgebungsabhängige Parser-Versionsnummer.
`project-empty.knxproj` lässt das zweite Gebäude leer.

Der bisherige CLI-Pfad verarbeitet nur `house[0]`. Bei gleichen Kürzeln erreicht
der Fall die Ausgabevalidierung mit doppeltem Channel `i_EG_RM1_LichtSchalten`.
Das ist kein verlässlicher Mehrgebäude-Vertrag; ein leeres zweites Gebäude wurde
ohne entsprechenden Hinweis akzeptiert.

Der vereinbarte erste sichere Vertrag lehnt mehr als ein oberstes Building oder
BuildingPart in `create_building()` mit einer verständlichen Fehlermeldung ab.
Die Grenze gilt gemeinsam für CLI, Web-Job und Vorschauen vor Adresszuordnung,
Export, Staging und Deployment. Auch ein leeres zweites Gebäude wird abgewiesen.
Einzelgebäude behalten ihre IDs und Ausgaben. Es gibt keine automatische Auswahl,
Umbenennung oder Zusammenführung von Gebäuden.

Für eine spätere vollständige Mehrgebäude-Ausgabe müssen Gebäudezuordnung,
Namensauflösung, IDs und Migration separat festgelegt werden. Bis dahin ein
eigenständiges Einzelgebäude-Projekt exportieren; Gebäude nicht nur durch Löschen
eines JSON-Knotens entfernen, da Geräte- und GA-Referenzen dazu gehören.

Die Core-/HTTP-Tests prüfen die Ablehnung, Wiederholung, Variante A/B/A,
Formatwechsel und unveränderte Live-Dateien. Der bestehende reale openHAB-Katalog
prüft für diese negativen Eingaben zusätzlich unveränderte REST-Entities, Logs
und unverwaltete Dateien nach bereits erfolgtem Einzelgebäude-Deploy/Rollback.
