# Installer-Recovery und echte systemd-Abnahme (#145)

## Automatisierte Fehler und Wiederholung

`tests/test_real_setup_recovery.py` führt das unveränderte `setup.sh` direkt und
über den echten Top-Level-Aufruf `install.sh --repair` aus. Gezielte Fehler bei
Helper-Installation, Runtime-Migration und Dienstneustart werden jeweils durch
einen zweiten erfolgreichen Aufruf repariert. Der CLI-Pfad prüft zusätzlich einen
fehlgeschlagenen `apt-get install`-Schritt: Exit 1, verständliche Paketmeldung,
kein Setup-/Installationserfolg und erfolgreicher Retry.

Der vorhandene restriktive Hostadapter begrenzt privilegierte Operationen auf
pytest-Temporärpfade. Die Venv-Vorprüfung läuft tatsächlich; Setup verwendet den
vorbereiteten Testinterpreter. Paketinstallation und systemd sind in diesen
Core-Tests modelliert. Uploads, Jobs, Backups, Generator-Konfiguration, bestehende
Secrets-Einträge, zuvor aktive Dienste und freigegebene Locks werden geprüft.

```bash
sudo -n env "PATH=$PATH" "$(command -v pytest)" \
  tests/test_real_setup_recovery.py tests/test_installer_dependencies.py \
  tests/test_installer_migration_repair.py tests/test_setup_unit_masks.py -q
```

## Wegwerfbare Debian-VM

Der Workflow `Installer recovery / real systemd` startet dieselbe gepinnte
Debian-VM-Action wie der openHAB-Katalog, mit Debian 13 und echtem systemd als PID 1.
`tests/smoke/installer_recovery_vm.py` läuft ausschließlich nach explizitem CI-Opt-in
als root auf diesem frischen System. Aufrufe auf vorhandenen Installationen werden
vor der Provisionierung abgewiesen. Nicht auf Produktivsystemen ausführen.

Die Abnahme kopiert den geprüften Checkout nach `/opt/knx_to_openhab` und verwendet
die tatsächlichen Installer, sudo-Aufrufe, Venvs, pip, Dateirechte und systemd-Units.
Nur synthetische Konfiguration, Uploads, Jobs und Backups werden angelegt. Eine
openHAB-Installation und KNX-Hardware sind für diese Installer-Abnahme nicht nötig.

- Fremde/unmarkierte Units am verwalteten Ort und aus dem systemd-Vendorverzeichnis
  werden durch den vollständigen CLI-Aufruf abgewiesen. Dateihashes, Dienstzustände
  und Startzeitpunkte bleiben erhalten; kein Dienstkonto oder Helper wird angelegt.
- Eine synthetische Symlink-Kollision im Migrationsziel lässt die echte Migration
  scheitern. Die vorhandenen Quelldaten bleiben erhalten; ein vorher aktiver echter
  Dienst wird wiederhergestellt und der Updater-Lock wird freigegeben.
- Nach Entfernen nur dieser Testkollision muss derselbe CLI-Aufruf erfolgreich sein.
- Zwei weitere Reparaturen prüfen HTTP-Health, aktive Web-UI/Timer-Dienste und den
  bytegleichen Erhalt externer Konfiguration, Secrets, Registry, Generator-Konfiguration,
  Job, Upload und Backup.
- Ein vollständiger Repair mit administrativ maskiertem Cleanup-Timer erhält die
  Maske und startet diesen Timer nicht. Web-UI und Nutzdaten werden weiter geprüft.

Das Artefakt `installer-recovery` enthält CLI-Protokolle, systemd-Diagnose,
Exitstatus und `result.json` mit einzelnen Phasen und Dateihashes. Konfigurations-
und Backup-Inhalte werden nicht hochgeladen. Der Workflow verlangt sowohl Exit 0
als auch einen vollständigen Bericht mit `status=passed`; ein abgebrochener Lauf
kann daher keine erfolgreiche Abnahme vortäuschen.

Der vorhandene Vertrag aus #87 erhält Administrator-Maskierungen und überspringt
deren Installation/Start. Diese kompatible Behandlung wird ausdrücklich beibehalten;
der pauschale Maskierungs-Abbruch im ursprünglichen Wortlaut von #145 wird präzisiert.
Erkannte Legacy-Units ohne neue Markierung bleiben weiterhin reparierbar.
