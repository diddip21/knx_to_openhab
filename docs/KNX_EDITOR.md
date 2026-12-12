# Optionaler KNX Editor

Der Proof of Concept bindet die Browseroberfläche von XKNX Editor 0.17.0 in LogiKNX2HAB ein. Der Editor läuft offline in einem eigenen Container. Der separate Gateway übernimmt langlebige WebSockets, während Gunicorn weiter die Generator-Web-UI und den Sitzungsprüfpunkt bedient. Projektdaten lassen sich manuell als Dateien austauschen. Alle Benutzer mit einer aktiven Sitzung dieser Web-UI teilen sich dieselbe Editorinstanz und dieselben Editorprojekte. Ein Anmeldewechsel schließt den alten Zugang, aber ein angemeldeter Administrator kann das weiterhin geöffnete Projekt übernehmen.

## Installation und Bedienung in der Web-UI

Unter **Dienste → KNX Editor** startet **Editor installieren** einen eigenen systemd-Job. Voraussetzung ist ein persönliches Web-UI-Passwort. Bestehende Generator-Installationen erhalten die Berechtigungen und die privilegierten Helfer einmalig über `sudo bash installer/migrate_sudoers.sh` aus einem aktuellen, vertrauenswürdigen Checkout. Ein aktuelles Setup installiert diese Helfer bereits.

Der Job verwendet den DietPi-Katalog für fehlendes Docker und APT für `python3-aiohttp`. Auf anderen unterstützten Linux-Systemen müssen beide Pakete bereits eingerichtet sein. Die Dienstkarte zeigt den Installationsfortschritt und bei einem Fehler die Option für einen erneuten Versuch. **Dienstlogs** öffnet die letzten Einträge der Installation, des Editors und des Gateways.

Nach der Installation die HTTPS-Origin, den Proxy und den Editorzugriff wie unten beschrieben einrichten. Danach startet, stoppt oder startet die Dienstkarte Editor und Gateway gemeinsam neu. Der Autostart ist separat einstellbar. **Editor öffnen** führt mit aktivierter Editoroption und sitzungsbasierter Anmeldung zur eingebetteten Oberfläche.

[Editor nachinstallieren](screenshots/issue-166-editor-install.png) · [Dienststeuerung](screenshots/issue-166-editor-service.png) · [Dienstlogs](screenshots/issue-166-editor-service-logs.png)

## CLI-Installation und HTTPS-Einrichtung

Voraussetzungen sind ein Linux-System mit systemd auf amd64 oder arm64, System-Python ab 3.13, eine eingerichtete LogiKNX2HAB-Installation, eine lokale rootful Docker Engine ohne UID-Remapping, `python3-aiohttp` aus der Distribution und ein HTTPS-Reverse-Proxy. Auf dem Raspberry Pi ist 64-Bit-DietPi auf Basis von Debian 13 (Trixie) der Referenzpfad.

| Voraussetzung | Installation auf DietPi |
| --- | --- |
| Python 3.13 und Venv-Unterstützung | `sudo dietpi-software install 130` |
| Docker Engine | `sudo dietpi-software install 162` oder der Opt-in-Befehl unten |
| Nginx für einen neu eingerichteten Proxy | `sudo dietpi-software install 85` |
| openHAB bei einer Neuinstallation | `sudo dietpi-software install 206` |
| aiohttp für den Gateway | `sudo apt install python3-aiohttp` oder der Opt-in-Befehl unten |

Verwende einen vorhandenen HTTPS-Reverse-Proxy weiter und konfiguriere dort den Editorpfad. DietPi behandelt Nginx, Apache und Lighttpd als konkurrierende Webserver. Auf Debian 13 ohne DietPi stellt `docker.io` den Daemon bereit und `docker-cli` liefert `/usr/bin/docker`. [DietPi-Softwarekatalog](https://dietpi.com/docs/software/), [DietPi-Webserver](https://dietpi.com/docs/software/webserver_stack/), [Debian-Pakete](https://packages.debian.org/trixie/docker.io).

1. Über **Dienste → KNX Editor → Editor installieren** installieren. Als CLI-Alternative im Checkout `sudo bash installer/editor/manage.sh install --with-dependencies` ausführen, wenn auf DietPi auch der fehlende Docker-Dienst und `python3-aiohttp` eingerichtet werden sollen. Mit vorbereiteten Voraussetzungen genügt `sudo bash installer/editor/manage.sh install`. Der Installer lädt das offizielle GHCR-Image anhand des festen OCI-Index-Digests und prüft Plattform, Quell-Repository, Version und Commit. Er legt eigene Dienste und Datenverzeichnisse an und lässt die Editor-Dienste zunächst gestoppt. Die Installation unterstützt Linux amd64 und arm64.
2. In `/etc/knxoh-editor/gateway.env` `KNXOH_EDITOR_ORIGIN=https://knx.example.org` setzen. Bei einer HTTPS-Adresse mit Sonderport gehört der Port zur Origin. `KNXOH_EDITOR_GENERATOR_PORT` entspricht dem Gunicorn-Port (Standard `8085`). `KNXOH_EDITOR_GATEWAY_PORT` ist der optionale Loopback-Port (Standard `18086`) und muss frei sein. Bei einer Änderung diesen Port auch im Nginx-Snippet ändern. Unverschlüsseltes HTTP wird nur für Loopback-Testadressen erlaubt.
3. Die `location`-Blöcke aus `installer/editor/nginx-location.conf` im selben HTTPS-Serverblock wie den Generator einbinden. Nginx soll für die Generator-Route `X-Forwarded-Proto`, `X-Forwarded-Host` und `X-Forwarded-For` aus der eigenen Verbindung setzen. Gunicorn auf `127.0.0.1` gebunden lassen und `trusted_proxy_hops` passend zur Zahl vertrauenswürdiger Proxies setzen (bei einem Nginx `1`), damit das Sitzungscookie über HTTPS das `Secure`-Attribut erhält. `sudo nginx -t` ausführen und bei Erfolg `sudo systemctl reload nginx`. Der Editor hängt unter `/knx-editor/` einschließlich relativ aufgelöster Dateien und WebSocket-Route. Die Generatorseiten bleiben am Root der Origin.
4. In der **Web-UI-Konfigurationsdatei** (üblicherweise `/etc/knx_to_openhab/config.json`) zusätzlich `"knx_editor_enabled": true` setzen. Im vorhandenen `auth`-Objekt `"enabled": true` und `"mode": "session"` setzen. Bestehende Felder einschließlich des Benutzers und der Proxy-Einstellungen beibehalten. Die Einstellung gehört zur Web-UI und erscheint nicht in der Generator-API `/api/config`. Anschließend `sudo systemctl restart knxohui.service` ausführen und im Browser neu anmelden.
5. In der Dienstkarte **Starten** wählen und **Editor öffnen** anklicken. Nach dem Start zeigt das Panel **Editor bereit · Offlinebetrieb** und lädt die Originaloberfläche. **Autostart aktivieren** richtet den Start beider Dienste beim Booten ein. Auf der CLI entsprechen diese Aktionen `sudo systemctl start knxoh-editor.service knxoh-editor-gateway.service` und `sudo systemctl enable knxoh-editor.service knxoh-editor-gateway.service`.

Der feste Image-Index lautet `sha256:1be037975cb37cccfe6024c3cac0aed8da3e2506d869282298740fbec010bd6c`. Die Plattform-Manifeste für `linux/amd64` und `linux/arm64` sind `sha256:45c85fc77f3e4cdce28008d3d1d8f8eca0648f5ac2e12d35b967040f66afebbc` und `sha256:9814d98678f4a5b80aff09832ad2be7a368e5e831311db40d369953e7ec62740`. Beide tragen die Versions- und Quelllabels des Release-Commits `7e03f1949effbbc753317929ccf31710d2b40465`. Administratoren können die separat veröffentlichte Upstream-Buildattestation zusätzlich mit folgendem Befehl prüfen. Siehe [XKNX-Releasenotizen](https://github.com/XKNX/xknx-editor/releases/tag/xknx-editor-v0.17.0) und [XKNX-Containerdokumentation](https://github.com/XKNX/xknx-editor/blob/xknx-editor-v0.17.0/docker/README.md).

```bash
gh attestation verify oci://ghcr.io/xknx/xknx-editor-web@sha256:1be037975cb37cccfe6024c3cac0aed8da3e2506d869282298740fbec010bd6c -R XKNX/xknx-editor
```

## Python 3.13 und Umstieg von Bookworm

Generator und Gunicorn laufen in einer eigenen Venv mit System-Python ab 3.13. Der Gateway verwendet `/usr/bin/python3` und das dazu passende Distributionspaket `python3-aiohttp`. Die gepinnten amd64- und arm64-Editor-Images enthalten Python 3.13.18. Die Produktionsabnahme auf Debian 13 prüft die Python-Nebenversion aller drei Komponenten. [Debian 13](https://packages.debian.org/trixie/python3), [Editor-Image](https://github.com/XKNX/xknx-editor/blob/7e03f1949effbbc753317929ccf31710d2b40465/docker/Dockerfile).

Für ein bestehendes DietPi mit Debian 12 (Bookworm) zuerst nach der DietPi-Anleitung auf Trixie wechseln. Anschließend aus dem aktualisierten Checkout `sudo bash installer/setup.sh` zur Reparatur der Python-Umgebung ausführen. Den optionalen Editor danach wie oben einrichten. [DietPi-Systemupgrade](https://dietpi.com/docs/dietpi_tools/system_maintenance/).

## Betrieb, Update und Entfernen

```bash
sudo systemctl status knxoh-editor.service knxoh-editor-gateway.service
sudo systemctl stop knxoh-editor.service
sudo systemctl start knxoh-editor.service
```

- Ein gestoppter, noch startender oder abgestürzter Editor liefert `editor_unavailable`. Der Gateway bleibt erreichbar und der Generator, openHAB und evcc laufen unabhängig davon. Bei `proxy_missing` erreicht der Browser den Flask-Fallback. Ist der Gateway-Loopback-Port belegt, melden der Gateway-Dienst und das Panel einen Fehler. `journalctl -u knxoh-editor-gateway.service -u knxoh-editor.service` zeigt Start- und Docker-Fehler ohne Editor-Zugriffsprotokoll.
- Für ein Editorupdate zuerst beide Editor-Dienste stoppen. `manage.sh install` aus dem gewünschten Stand erneut ausführen und anschließend beide starten. Image und Herkunft werden vor dem Kopieren der Dienstdateien geprüft. Eine belegte Containeridentität oder fremde systemd-Unit bricht den Vorgang ab. Der Generator-Updater verwaltet weiterhin nur Generator-Releases und verändert keine installierten Editor-Dateien. Der Editor-Installer verwendet die gemeinsame Wartungssperre gegen paralleles Generator-Setup und -Entfernen. Nach einem Generator-Rollback ohne Sitzungsprüfpunkt verweigert der Gateway den Zugriff.
- Vor einer vollständigen Generator-Deinstallation den Editor mit `sudo bash installer/editor/manage.sh remove` entfernen. Das Script stoppt und deaktiviert die beiden eigenen Dienste und entfernt deren Programmdateien. Es erhält das Image, das Dienstkonto sowie `/etc/knxoh-editor` und `/var/lib/knxoh-editor` für eine spätere Neuinstallation. Danach das Nginx-Snippet entfernen, Nginx neu laden und `knx_editor_enabled` entfernen oder auf `false` setzen. Zum Sichern der Editordaten den Editor vorher stoppen.

## Zugriff und Isolation

- Der Container verwendet `--network none`, einen unprivilegierten Benutzer, ein schreibgeschütztes Root-Dateisystem ohne Linux-Capabilities und keine veröffentlichten Ports. Der Start ruft das Upstream-Modul direkt mit `--no-connect` und `--no-bus-writes` auf. Das Standard-Entrypoint des offiziellen Images setzt seine Argumente selbst. Die Offline-Netzwerkgrenze wirkt auch bei einem manuellen Verbindungsversuch im Editor. KNX/IP-Tunnel und ihre begrenzte Kapazität, Multicast, KNX Secure und USB-Verbindungen sind daher im PoC außerhalb des getesteten Betriebs.
- Der Editor sieht nur seine eigenen persistenten Verzeichnisse `/var/lib/knxoh-editor/data` für Einstellungen, Katalog, Cache und Editor-Backups sowie `/var/lib/knxoh-editor/projects` für Projektdateien und Exporte. Im Editor kann ein dedizierter Backup-Pfad unter `/data` gewählt werden. Live-Dateien von openHAB, Generator-Backups und der Docker-Socket werden nicht eingebunden. Der Unix-Socket zum Editor liegt in einem privaten Runtime-Verzeichnis. Ein Hostadministrator mit Root- oder Docker-Rechten kann diese Grenze selbst aufheben.
- Der aiohttp-Gateway läuft als eigener Dienst und lauscht nur auf Loopback. Er prüft das normale Web-UI-Sitzungscookie über `GET /api/editor/session` vor jedem Editorzugriff und erneut alle drei Sekunden während eines WebSockets. Logout, Ablauf, eine geänderte Zugangskonfiguration nach Web-UI-Neustart und ein ausgefallener Prüfpunkt schließen den Socket bei der nächsten Prüfung. Das Upstream-Cookie wird vom Gateway pro Web-UI-Sitzung abgeleitet und intern gehalten. Der Editor erhält weder das Web-UI-Cookie noch das Authorization-Headerfeld.
- Upload und WebSocket erfordern die konfigurierte exakte Browser-Origin. Der bestehende Generator behandelt seine eigenen Schreibzugriffe weiter mit seinen CSRF-Token. Der Gateway nimmt nur bekannte Editorpfade an, begrenzt Uploads auf 100 MiB, unterbindet externe Weiterleitungen und sendet angebotene Dateien als Download. Der Editorpfad enthält keinen MCP- oder `/host`-Proxy. Der Zugriff auf Online-Kataloge und projektspezifische Diagnosen, die eine KNX-Verbindung brauchen, entfällt offline. Die Editoroberfläche bleibt die Oberfläche des Upstream-Projekts, das Image wird direkt von XKNX bezogen. Siehe [Upstream-Lizenz](https://github.com/XKNX/xknx-editor/blob/xknx-editor-v0.17.0/LICENSE).
- Routinemäßige Proxy-Zugriffsprotokolle für Editorpfade sind deaktiviert. Upstream-Anwendungslogs liegen im flüchtigen Containerbereich. Testprojekte, Zugangsdaten, ETS-Assemblies und Schlüssel gehören weder in Diagnoseanhänge noch ins Repository.

## Manuelle Abnahme

1. Ohne `knx_editor_enabled` die Web-UI und den CLI-Generator wie gewohnt verwenden. Es gibt keinen Editor-Menüpunkt. Anschließend den Editor nach der Installationsanleitung aktivieren. Vor der Anmeldung müssen direkte Aufrufe von `/knx-editor/`, `/knx-editor/status`, `/knx-editor/files/test/test` und ein WebSocket-Handshake auf `/knx-editor/ws` verweigert werden. Nach der Anmeldung im Entwicklertool die Verbindung auf `wss://<origin>/knx-editor/ws` mit Status 101 prüfen. In einem zweiten Tab abmelden und den Verbindungsabbruch kontrollieren.
2. `tests/fixtures/openhab_e2e/t03-metadata/flags-11.knxproj` über **Open Project** und **Upload from This Computer** importieren. Die Arbeitskopie als `.xknx` speichern. Im Reiter **Group Addresses** Adresse `1/0/1` auswählen, den Namen zu `=EG +RM1 LichtAbnahme:(Schalten)` ändern und `influx` in die Beschreibung eintragen. Das Projekt über den ETS-Export als `.knxproj` herunterladen. Für diese synthetische Probe **Export Without Certificate** und anschließend **Export Anyway** wählen. Dabei entsteht eine Datei ohne gültige ETS-Signatur.
3. Den Download im Generator zunächst über **Struktur-Vorschau** prüfen. Danach normal hochladen und die Staging-Vorschau und den Diff prüfen, ohne Deploy auszulösen. Bei Ablehnung, beschädigter Struktur oder verlorenen Metadaten das untersuchte Exportformat und die konkrete Abweichung dokumentieren. Eine Signatur, ein Projektpasswort oder KNX Secure sind gesonderte Abnahmefälle. Ein ETS-kompatibel signierter Export kann eigene ETS-Assemblies und eine gültige ETS-Lizenz erfordern. Es werden keine proprietären Dateien mitgeliefert.
4. Den Editor stoppen und den verständlichen Fehler im Panel prüfen. Erneut starten und die Projektdateien prüfen. Die Installation mit fehlendem Docker und mit kollidierendem Gateway-Port auf einer isolierten Maschine prüfen. Editor entfernen, wieder installieren und prüfen, dass Einstellungen und Projekte vorhanden sind. Tests gegen produktive KNX-Anlagen sind für diesen Offline-PoC nicht vorgesehen.

## Beobachtungen aus dem Browsertest

Die portable Originaloberfläche unter Windows lief im echten Chromium mit Nginx, einem lokalen TLS-Testzertifikat, dem optionalen Gateway und Flask. Für diese Probe lief der Editor über privates Loopback-TCP anstelle des Linux-Unix-Sockets. WebSocket-Handshake, TLS-Sitzungscookie, Abmeldung und der manuelle Import und Download ließen sich prüfen. Der Screenshot des bearbeiteten Projekts zeigt `1/0/1` mit geändertem Namen und `influx` sowie den Status **Bus writes blocked**. Die zweite Aufnahme zeigt das Panel nach dem Beenden des Editors. [Bearbeitetes Projekt](screenshots/issue-166-knx-editor-project.png), [gestoppter Editor](screenshots/issue-166-knx-editor-stopped.png).

Der Export wechselt von Schema 20 auf Schema 23. Alle 22 Gruppenadressen, ihre DPTs und die Kommunikationsobjekt-Zuordnungen blieben erhalten. Der Name und die Beschreibung von `1/0/1` änderten sich wie vorgesehen. Die Vorschau erkannte das Testgebäude, seine Raumstruktur und die HomeKit- und Alexa-Flags aus dem Projektkommentar. Die Geräteproduktdaten fehlten im Export. Die Detaildaten der Kommunikationsobjekte, darunter Objekt-DPTs und Flags, sowie die erkannte Gateway-IP `192.0.2.1` gingen für dieses Fixture verloren.

Der Generator nahm den Export an und lieferte seine Projektvorschau. Der Staging-Job endete auf Windows an der bestehenden POSIX-Pfadprüfung für `openhab_path`. Der Generator-Diff dieser exportierten Datei, ETS-Signatur, passwortgeschützte Projekte und KNX Secure bleiben eigene Abnahmefälle.

Bei Änderungen an der Editor-Integration führt der reguläre Installer-Workflow zusätzlich `tests/smoke/editor_vm.py` in seiner kurzlebigen Debian-13-VM aus. Er prüft fehlenden Docker-Dienst, Installation und Wiederholung, Portkonflikt, Systemd-Lifecycle, Isolation, Browser-Protokolle über Gunicorn und Nginx/TLS sowie Datenerhalt nach Entfernung. Docker und die anderen Prüfvoraussetzungen werden ausschließlich in dieser CI-VM für den Test bereitgestellt.
