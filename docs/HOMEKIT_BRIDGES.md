# HomeKit-Bridges: Zuordnung und tokenfreie Einrichtung

## Verhalten und sichere Vorgaben

Ohne `general.homekit_bridge_count` und mit dem Standardwert `1` bleiben alle
Accessories auf Bridge 1. Auch nach 130 Accessories wird keine weitere Bridge
vorausgesetzt. Oberhalb dieser Planungsschwelle erscheint eine Warnung; eine
bereits überbelegte reale Bridge wird dadurch nicht repariert.

Eine ausdrücklich eingetragene ganze Zahl N > 1 verteilt jeweils 130 Accessories
auf die Bridges 1 bis N. Bei mehr als N × 130 Accessories scheitert die
Generierung vor dem Export. Eine komplexe HomeKit-Root-Gruppe zählt einmal;
ihre Characteristics zählen nicht zusätzlich und erhalten kein eigenes
`instance`. Die drei Durchläufe der Geräteerkennung bleiben unverändert.
Legacy schreibt `instance=2` unquotiert; YAML enthält dafür eine Zahl.
Andere Metadaten, Schlüssel und Endlagen-/Stop-Optionen behalten ihr Verhalten.

## Einrichtung auf demselben Gerät

Der Generator und openHAB werden lokal auf demselben Linux-Gerät betrieben.
Die Bridge-Einrichtung verwendet **lokale Dateien**, keinen openHAB-API-Token.

1. Die HomeKit-Systemintegration muss in openHAB installiert sein.
2. Im HomeKit-Tab die gewünschte Anzahl eintragen, beispielsweise 2.
3. **Dateikonfiguration prüfen** zeigt die bekannten Werte aus den lokalen
   Konfigurationsdateien. Das ist keine Abfrage laufender Bridges.
4. **Bridges einrichten & speichern** schreibt die Anzahl in die native
   HomeKit-Servicekonfiguration und speichert danach den Generatorwert.
5. Prüfen, ob openHAB die Datei übernommen hat. Jede zusätzliche Bridge in
   Apple Home koppeln. Danach Items neu generieren, Vorschau prüfen und deployen.

Die [offizielle HomeKit-Anleitung](https://www.openhab.org/addons/integrations/homekit/#global-configuration)
unterstützt `$OPENHAB_CONF/services/homekit.cfg` mit beispielsweise:

```properties
org.openhab.homekit:instances=2
```

Das Add-on verwendet fortlaufende Ports. Die Kopplung jeder zusätzlichen Bridge
in Apple Home bleibt manuell; eine Zuweisung an eine fehlende Bridge macht das
Accessory unsichtbar. Die [Anleitung zu mehreren Instanzen](https://www.openhab.org/addons/integrations/homekit/#multiple-instances)
nennt 149 Geräte neben der Bridge als Protokollgrenze. Die 130er-Schwelle des
Generators ist eine konservative Verteilungsregel. Manuell angelegte weitere
Accessories werden dabei nicht mitgezählt.

Das normale Speichern der Generator-Konfiguration bleibt möglich, wenn die
Bridges bereits anderweitig eingerichtet wurden. Für die CLI gilt derselbe
Generatorwert im vorhandenen `general`-Objekt:

```json
"homekit_bridge_count": 2
```

## Was der lokale Helfer ändert

Der Helfer ändert ausschließlich den Zahlenwert der HomeKit-Einstellung
`instances`. Gibt es eine eindeutige Definition in einer vorhandenen
`services/*.cfg`, bleibt sie an ihrem bisherigen Ort. Ohne vorhandene Definition wird der
voll qualifizierte Schlüssel in `services/homekit.cfg` ergänzt.

Kommentare, PIN, Name, Netzwerkadresse, weitere Optionen und Zeilenenden bleiben
erhalten. Eigentümer, Dateirechte und vorhandene erweiterte Attribute werden
beibehalten. Das Ersetzen erfolgt über eine synchronisierte temporäre Datei
und atomare Umbenennung. Mehrdeutige Definitionen, nicht unterstützte Zahlen,
Symlinks/Hardlinks und erkannte parallele Änderungen führen zum Abbruch.

Ein exklusiver `pid:org.openhab.homekit`-Abschnitt kann bei erneutem Einlesen
auch andere, nur in Main UI gespeicherte Werte zurücksetzen. Deshalb wird eine
notwendige Änderung einer solchen Datei zur manuellen Prüfung zurückgewiesen;
Lesen und ein bereits ausreichender unveränderter Wert bleiben möglich.

Um zuvor in Main UI eingerichtete höhere Anzahlen zu erhalten, liest der Helfer
zusätzlich `$OPENHAB_USERDATA/config/org/openhab/homekit.config`. Diese
ConfigAdmin-Datei wird **nicht verändert**. Gespeichert wird mindestens das
Maximum aus bekanntem Dateiwert, zuletzt gespeichertem ConfigAdmin-Wert und
gewünschter Anzahl. Die Zahl wird dadurch nicht absichtlich verringert.
Während der Einrichtung keine parallelen manuellen HomeKit-Änderungen vornehmen;
ein Dateischreibvorgang ist keine atomare Transaktion mit der laufenden Java-Anwendung.

Vor einer Änderung entsteht eine Sicherung im geschützten Verzeichnis
`$KNXOH_CONFIG_DIR/homekit-backups` (Verzeichnis `0700`, Dateien `0600`, root).
Sie enthält den vorherigen Dateiinhalt, bei vorhandener PIN also vertrauliche
Daten. Die Web UI erhält nur eine Bestätigung, keine Inhalte dieser Sicherung.
Die Sicherung dient der gezielten administrativen Wiederherstellung.

Ein Item-Rollback oder eine kleinere Aufteilungszahl entfernt keine Bridges und
löscht keine Pairings. Auch wenn der anschließende Generator-Save scheitert,
bleibt die additive Dateikonfiguration erhalten; die UI meldet den Teilerfolg.
Bei einer Zeitüberschreitung zuerst erneut prüfen, da die Datei bereits geändert
sein könnte. Keine blinde Wiederholung oder automatische Reduktion.

## Installer und Berechtigungen

Der aktuelle Installer bzw. `fix_permissions.sh` installiert die root-eigenen
Helfer unter `/usr/local/libexec/knx_to_openhab/` und die exakte sudoers-Aktion
`knxohui-service-update homekit-bridges`. Die Web UI erhält keine allgemeinen
Schreibrechte auf `services/` und keine freie Root-Kommandoausführung.

Der privilegierte Helfer läuft mit Python `-I`, lädt nur geprüften
installer-eigenen Code und akzeptiert ausschließlich Status bzw. eine numerische
Mindestanzahl über seine lokale JSON-Schnittstelle. Pfade können dabei nicht
mitgegeben werden. Eine eigene Sperre serialisiert diese Aktionen über Prozesse.
Der bestehende Web-UI-Login und der Origin-/CSRF-Schutz gelten weiterhin.

Konfigurations- und Userdata-Verzeichnis werden beim Setup erkannt und als
root-geschützte Pfade registriert. Standardinstallationen liefern die Userdata-
Angabe über `openhab-cli info`. Bei abweichenden Installationen kann der
Administrator `OPENHAB_USERDATA` beim Setup/Berechtigungsrepair ausdrücklich
setzen. Ist der Pfad unbekannt oder der Helfer noch nicht installiert, zeigt
die UI eine Setup-Meldung; es wird kein Pfad geraten oder Token verlangt.

Bestehende Installationen benötigen einmal das aktuelle Setup oder die
Berechtigungsreparatur aus demselben Versionsstand. Der normale App-Updater
erteilt sich keine neuen Root-Rechte. Auf einem frisch eingerichteten Gerät
erfolgt die Installation des Helfers zusammen mit dem übrigen Setup.

Die CLI verwendet unter dem Dienstbenutzer und der installierten Python-/
Pfadumgebung dieselbe eingeschränkte lokale Aktion:

```sh
python -m web_ui.backend.homekit_bridges             # lokale Dateiwerte prüfen
python -m web_ui.backend.homekit_bridges --count 2   # mindestens zwei Bridges
```

Der CLI-Einrichtungsschritt verändert keine Generator-Konfiguration. Danach den
Generatorwert setzen und wie gewohnt generieren. Frühere API-Token-Dateien
werden nicht mehr gelesen; sie bleiben zum Schutz bestehender privater Dateien
von Git und Release-Archiven ausgeschlossen.

## Historischer Befund

[d6a0bc8 vom 22.07.2024](https://github.com/diddip21/knx_to_openhab/commit/d6a0bc81b187c7f41e91df2a8d6a19fb676d991b)
führte `instance` für die Bridge-Verteilung ein.
[b53e2e4 vom 30.07.2024](https://github.com/diddip21/knx_to_openhab/commit/b53e2e478b16139dc8034552194d48d15c57a7ee)
änderte den Schlüssel zu `Instance`. Gemeint war eine Bridge, keine Accessory-ID.
Schon [openHAB 4.2.0](https://github.com/openhab/openhab-addons/blob/4.2.0/bundles/org.openhab.io.homekit/src/main/java/org/openhab/io/homekit/internal/HomekitTaggedItem.java)
verwendet Kleinschreibung. Der [Selektor in 5.2.4](https://github.com/openhab/openhab-addons/blob/5.2.4/bundles/org.openhab.io.homekit/src/main/java/org/openhab/io/homekit/internal/HomekitChangeListener.java)
erwartet eine Zahl; fehlende/anders typisierte Angaben fallen auf Bridge 1 zurück.
Der [Lebenszyklus der Integration](https://github.com/openhab/openhab-addons/blob/5.2.4/bundles/org.openhab.io.homekit/src/main/java/org/openhab/io/homekit/internal/HomekitImpl.java)
erklärt auch die Vorsicht beim Reduzieren: Entfernte Instanzen können ihren
Pairing-Speicher verlieren.

Die PID-Zuordnung der nativen Dateien folgt dem
[ConfigDispatcher in openHAB 5.2.4](https://github.com/openhab/openhab-core/blob/5.2.4/bundles/org.openhab.core.config.dispatch/src/main/java/org/openhab/core/config/dispatch/internal/ConfigDispatcher.java).
Die unterstützten integralen ConfigAdmin-Werte folgen dem
[Felix-Konfigurationsformat](https://github.com/apache/felix-dev/blob/master/configadmin/src/main/java/org/apache/felix/cm/file/ConfigurationHandler.java).

## Oberfläche und offene Laufzeitprüfung

Die Ansichten stammen aus dem echten, isolierten Flask-Testserver mit anonymen
Testdaten. Im Browser-Test wird der lokale Helfer emuliert; seine tatsächlichen
Dateioperationen haben separate Linux-Tests. Das ersetzt keine reale openHAB-Abnahme.

![HomeKit-Einstellungen und unabhängige Rollladenoptionen](screenshots/homekit-settings.png)

![Tokenfreie lokale HomeKit-Bridge-Einrichtung](screenshots/homekit-bridge-setup.png)

Mit installierter openHAB-/Add-on-Version bleibt zu prüfen: Übernahme der Datei,
mDNS-Sichtbarkeit, Kopplung zusätzlicher Bridges und einfache/komplexe Accessories
auf Bridge 2 samt unveränderten Characteristics, Endlagen- und Stop-Funktionen.
Quellenanalyse, Dateiverifikation und Exporttests belegen diese Laufzeitpunkte
nicht. Issue #113 bleibt bis zu entsprechenden Belegen geöffnet.
