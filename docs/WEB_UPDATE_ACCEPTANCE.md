# Web-UI-Update und transaktionales Rollback (#144)

`tests/update_e2e/` verbindet den echten Browser mit Flask, der persistenten
Update-Queue, `launch_update.sh`, `run_update_request.py` und `update.sh`.
Die bestehenden Komponenten- und gemockten Browsertests bleiben bestehen.

## Fälle und Assertions

- Erfolg: von `v1.2.3` auf das lokale Testrelease `v1.4.0`. Nach Aktivierung
  beantwortet die echte neue Flask-Anwendung den Healthcheck zunächst mit 503.
  Zu diesem Zeitpunkt sind weder Erfolgsmarker noch Erfolgsdialog erlaubt.
  Nach Freigabe müssen Healthcheck, Worker-Exit 0, aktive Metadaten und der
  request-spezifische Erfolgsdialog übereinstimmen.
- Fehler: dieselbe Aktivierung mit dauerhaft fehlschlagendem Kandidaten-Healthcheck.
  Der echte Updater muss die vorherige Version reaktivieren und deren Healthcheck
  bestehen. Worker-Exit 1, Fehler-/Rollback-Log und ausbleibender Erfolgsdialog
  werden gemeinsam geprüft.
- Bestehende externe Web-Konfiguration, synthetische Secrets, Generator-Konfiguration,
  Jobdatensatz, Upload und vorhandenes Backup bleiben bytegleich. Das zusätzlich
  erstellte Pre-Update-Backup wird geöffnet und auf die ursprünglichen Nutzdateien
  geprüft. Queue-Dateien verschwinden; beide Update-Locks sind wieder verfügbar.

## Testgrenzen

Alle Installations-, Konfigurations-, Daten-, Backup-, Registry- und Lockpfade
liegen unter einem eigenen pytest-Temporärverzeichnis. Die produktiven Prüfungen
für Maintenance-Lock-Eigentümer und Verzeichnisrechte bleiben aktiv; deshalb
läuft der separate Linux-CI-Job als root. Keine Host-Units oder sudoers-Dateien
werden geschrieben, keine echten Dienste gestartet oder gestoppt.

Ein ausschließlich in Fixture-Interpretern geladenes `sitecustomize.py` begrenzt
`requests`/`urllib` auf genaue lokale GitHub-Antworten und Loopback-HTTP am
konfigurierten Testport. Der echte
Release-Verifier prüft HTTPS-URLs, Prüfsumme, Git-Blobmanifest, Quellarchiv und
das mit dem ausgewählten Release-Builder rekonstruierte Artefakt. Anwendungscode
und Builder stammen aus dem aktuellen Checkout; nur Version/Commit und GitHub-
Antworten sind lokale Testdaten. Unbekannte externe URLs schlagen fehl.

Der restriktive Dienstadapter ersetzt ausschließlich privilegierte Hostaktionen.
Ein Restart startet tatsächlich einen neuen Flask-Prozess aus dem ausgewählten
Release. Der Worker läuft unabhängig weiter. Neue venvs verwenden bereits in CI
installierte Pakete; `pip install` und `pip check` laufen echt mit `PIP_NO_INDEX=1`.
Es gibt keine neuen Projektabhängigkeiten und keine neue Produktionsoption.

Dieser Test ersetzt keinen echten systemd-/DietPi-Smoke-Test (#145) und führt
keine Konfigurationsmigration ein (#143). Frontend und API bleiben unverändert.
Screenshots werden aus echten synthetischen Testläufen als CI-Artefakte erzeugt.

## Ausführen

Auf einem wegwerfbaren Linux-Runner ohne vorhandene KNX-Installation nach
Installation von `requirements-dev.txt` und Playwright/Chromium:

```bash
sudo -n env "PATH=$PATH" "PLAYWRIGHT_BROWSERS_PATH=$PLAYWRIGHT_BROWSERS_PATH" \
  KNXOH_RUN_UPDATE_E2E=1 "$(command -v pytest)" \
  tests/update_e2e/ -v -m ui --browser=chromium
```

Ohne explizites Opt-in oder außerhalb von Linux werden die Fälle übersprungen.
Der CI-Job `Web update / transactional rollback` führt beide Fälle aus und
veröffentlicht synthetische Server-/Worker-/Update-Logs, Grenzadapter-Protokolle,
Exitstatus, Screenshots, JUnit-Ergebnisse und einen maschinenlesbaren Abschlussbericht
mit aktiver Version und SHA-256-Werten der erhaltenen Dateien unter `web-update-acceptance`.
Konfigurationsdateien und Backup-Inhalte werden nicht als Artefakte veröffentlicht.
