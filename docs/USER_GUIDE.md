# User Guide — KNX to OpenHAB Generator

This guide explains how to prepare your ETS project, configure the generator, and understand how KNX data types are mapped to OpenHAB items.

Projects currently support one top-level building. A project with multiple buildings
(including an empty second building) is rejected before generation or deployment with
“Multiple buildings are not supported”. Export a separate single-building project;
existing single-building IDs and output remain unchanged. The generator does not select,
merge or rename buildings automatically. See the [supported contract and synthetic case](
../tests/fixtures/openhab_e2e/t11-multiple-buildings/README.md).

## Quick Start

1. **Upload** your `.knxproj` (or JSON dump) via the Web UI or CLI
2. **Preview** the building structure to verify floors/rooms
3. **Process** and check Generated Files + Reports (unknown, partial, completeness)
4. **Fix ETS naming** or **enable Auto-Place** if you want quick placement
5. **Deploy** when you're happy with the output

![UI overview](../docs/images/ui-home.png)

## Table of Contents

1. [Command Line Usage (CLI)](#command-line-usage)
1. [Configuration (`config.json`)](#configuration-configjson)
1. [ETS Project Preparation](#ets-project-preparation)
1. [Reprocessing Existing Projects](#reprocessing-existing-projects)
1. [Logic & Mappings](#logic--mappings)
1. [Troubleshooting](#troubleshooting)

---

## Command Line Usage

You can run the generator directly from the command line without the Web UI:

```bash
python knxproject_to_openhab.py --file_path "MyHouse.knxproj"
```

**Parameters:**

- `--file_path`: Path to your `.knxproj` file or JSON dump. If omitted, a file picker opens.
- `--knxPW`: Password for protected KNX project files.
- `--readDump`: Read from JSON dump instead of `.knxproj`.
- `--version`: Print the installed application release tag, or a development build
  label with its Git commit when available, and exit without processing a project.
  Run `python knxproject_to_openhab.py --version`; unknown version information
  is reported explicitly.

For an explicitly named JSON file, `--readDump` is required. The CLI detects `.json` automatically only when you choose it through the file picker:

```bash
python knxproject_to_openhab.py --file_path "project.knxproj.json" --readDump
```

**Example with password:**

```bash
python knxproject_to_openhab.py --file_path "project.knxproj" --knxPW "password"
```

The CLI uses the same `config.json` and generates the same output as the Web UI.
For installed Web UI service management, see the
[Web UI guide](../web_ui/README.md#manage-openhab-and-evcc-services).

## Web UI vs CLI

- **Web UI**: Best for interactive uploads, quick config edits, and report review (unknown/partial/completeness).
- **CLI**: Best for automation or headless environments.

The Web UI exposes **reports** in the *Expert* panel (View / Download / Copy):
- `unknown_report.json` (generated even when `addMissingItems` is disabled)
- `partial_report.json`
- `completeness_report.json` (checks for missing required channels and recommended feedback)

**Expert Reports panel:** enable **Expert** in the *Generated Files Statistics* section to see the reports list and open the full, human‑readable recommendations via **View**.

**Completeness rules (summary):**
- **Required:** dimmer → `position`; rollershutter → `upDown`; switch/number/string/datetime → `ga`
- **Recommended:**
  - dimmer → one of `switch` or `increaseDecrease`
  - rollershutter → one of `stopMove` or `position`
  - switch/number → status feedback (`ga` with `+<` status binding)
  - number with HVAC DPT 20.102 → status feedback if missing

## First-Run (Recommended Flow)

1. **Upload** your `.knxproj` (or JSON dump)
2. **Preview Structure** to verify floors/rooms
3. **Process** and check **Generated Files** + **Reports**
4. **Fix ETS naming** or **enable Auto‑Place** if you want quick placement
5. **Deploy** when you’re happy with the output

## Configuration (`config.json`)

The `config.json` file controls global settings for the generator.

### Key Settings

- **`output_format`**: Selects the model format.
  - `legacy` (default during the migration period): separate `.things`, `.items`, and `.sitemap` files.
  - `yaml`: one native openHAB 5.2 `version: 1` model.

- **`yaml_path`**: Target for the native YAML model.
  - Default: `openhab/yaml/knx.yaml` (or `$OPENHAB_CONF/yaml/knx.yaml` when openHAB is detected).

- **`drop_words`**: A list of words to remove from item labels to keep them short.
  - _Example_: If you have a group address "Kitchen Light Right", and "Light" is in `drop_words`, the label becomes "Kitchen Right" (assuming the icon already indicates it's a light).
  - _Note_: Words are NOT dropped if doing so would result in an empty label.

- **`openhab_path`**: The output directory for generated files.
  - Default is `openhab`.
  - If running on the OpenHAB server, this might point to `/etc/openhab`.

- **`general.auto_place_unknown`**: Automatically creates missing floors/rooms for unknown group addresses.
  - The Web UI default is `false` (`web_ui/backend/storage.py`). Unknowns remain in the report so you can fix naming/structure in ETS.
  - The checked-in CLI `config.json` default is `true` (`config.json`). Unknowns get auto-placed into newly created floor/room nodes.

- **`general.homekit_*`**: HomeKit metadata controls. `homekit_enabled` (`true`/`false`) overrides ETS project-comment detection; when absent, ETS decides. `homekit_rollershutter_sendUpDownForExtents` defaults to `true` even when missing, converting 0%/100% position commands into UP/DOWN. `homekit_rollershutter_stop` and `homekit_rollershutter_stopSameDirection` are independent, optional, and off by default.

- **`dimmer`**: Configuration for dimmer detection.
  - `absolut_suffix`: Suffixes in the GA name identifying the absolute dimming value (e.g., "Dimmen absolut", "Helligkeitswert").
  - `status_suffix`: Suffixes identifying the status GA (e.g., "Status Dimmwert", "Rückmeldung Dimmen").

- **`switch`**: Configuration for switch detection.
  - `status_suffix`: Suffixes identifying the status GA (e.g., "Status", "Rückmeldung").

## Model Format and Live Gateway IP

The Web UI exposes the model format under **Settings → General** and gateway controls under **Settings → Devices**.

- **Legacy DSL** is the default and writes separate `.things`, `.items`, and `.sitemap` files.
- **YAML** writes the complete native openHAB 5.2 `version: 1` model—including Things, Items, and Sitemaps—to `openhab/yaml/knx.yaml`. Known OpenHAB versions below 5.2 block YAML generation and deployment. If the installed version is unknown, the UI warns; live gateway actions remain disabled until version 5.2 or newer is confirmed.
- Changing format is applied through the usual **Save & Reprocess → stage preview → Deploy** flow. The live configuration is backed up. If the managed model files change between DSL and YAML, an already-running systemd `openhab.service` is stopped while the files are written and started again afterwards. Expect a brief interruption of openHAB automations during a format switch. Deployment clears old model files in place so it does not need directory-delete permissions; rollback uses the same controlled service pause when changing formats.
- Provision the YAML target file and its parent directory before deploying YAML. Deployment writes only to existing managed regular files and does not create a missing YAML target. Installer-managed targets are provisioned during setup; if you change `yaml_path`, provision that new target before deployment.

Set `output_format` to `yaml` in the Web UI or `config.json` to generate a native openHAB 5.2 file:

```json
{
  "output_format": "yaml",
  "yaml_path": "openhab/yaml/knx.yaml"
}
```

The resulting document contains `version: 1` and the `things`, `items`, and `sitemaps` sections. The generator validates Item names, parent Groups, Bridge references, Item-channel links, and Sitemap Item references before replacing the target file.

Migration is intentionally explicit: never load the generated legacy model files and `knx.yaml` at the same time, because they define the same entity IDs. A Web UI deployment backs up the live configuration and clears the generated model files from the other format. The empty files remain in place so deployment does not need directory-delete permissions; rollback restores their backed-up contents.

Same-format deployments continue to use live reload. A previously stopped or absent service remains stopped. If a write or service start fails, deployment restores the original file bytes before attempting recovery startup; incomplete recovery leaves openHAB stopped and reports the error. This deployment flow requires the start/stop permissions for `openhab.service` in the restricted sudoers policy from setup or permission repair. CLI exports do not manage services: stop openHAB yourself before changing formats and start it after the export. Emptying an active legacy Things file alone does not reliably unload its cached definitions in openHAB 5.2.

Allow the format-switch request to finish: a slow JVM shutdown can take up to the systemd stop timeout (120 seconds in the official openHAB package). The application allows up to 150 seconds for stopping and 60 seconds for starting, with up to ten minutes for the complete request including failure recovery. Check the reported result before retrying a deployment.

Automatic service control applies only when the output root matches the protected installer registration. Temporary/unregistered output directories use file-only deployment and never pause a host service. If an unregistered directory is actually loaded by openHAB, stop/start that service yourself when switching formats, as for a CLI export.

`influxdb.persist` remains in the persistence directory. The existing stateful `fenster.rules` also remains textual; wrapping its body in a YAML Script action would reset its counters and change the 15-minute notification behavior. Each execution now looks up window-contact items in the current Item Registry, rather than retaining stale item references across model reloads.

The gateway IP field has two distinct uses. The live action targets only the managed file from the last successful deployment, displayed relative to the OpenHAB root; pending format or path selections do not redirect it.

1. **Save Config** stores an override for a future generation. Leave it blank to use ETS detection on a later generation.
2. **Apply IP to live OpenHAB file** validates the IPv4/IPv6 address and updates only the gateway bridge configuration in the complete deployed model file, preserving all other YAML sections or DSL Things. It also stores the override for a future generation, without reprocessing ETS. This action does **not** restart OpenHAB or check whether the bridge came online; the message confirms only that the file was updated.

Use **Restore ETS address** to return to the gateway address detected by the last successfully deployed ETS project and clear the saved override. The action is unavailable until a deployed ETS source is available. If that project had no detected gateway IP, reset restores the generated KNX router mode instead.

After a successful live apply or ETS reset, **Undo last live change** can restore the prior managed model file and gateway override. Undo is one level only and is disabled after a new deployment, if the deployed job or target changes, or if the managed file contents no longer match the saved snapshot. It never overwrites later changes or restores other generated files; a subsequent live change replaces the one-level Undo snapshot.

The live IP actions never restart the service or connect to the OpenHAB REST API. They do not claim that OpenHAB has reloaded the file or that the bridge is online. If OpenHAB does not reload the changed file, check the Things status in OpenHAB and restart the service manually using the existing service controls.

See the [gateway settings screenshots](screenshots/knx-gateway-live-ip.md).

Official format reference: [openHAB YAML Configuration](https://www.openhab.org/docs/configuration/yaml/).

---

## ETS Project Preparation

The generator relies partly on your ETS project structure and naming conventions. You can also use the **Description** field of Group Addresses (GAs) in ETS to pass special instructions.

### Project options and ETS fields

Project options belong in the project comment: `homekit=true;alexa=false`.
In ETS6, consult **Project details → Details → Description**; the official
[project wizard](https://support.knx.org/hc/en-us/articles/360007432720-Project-Wizard)
uses the term comment. The application retains the standard XML attribute
`ProjectInformation.Comment`, which xknxproject 3.12 otherwise omits, including
password-protected archives and RTF text. This path is tested with synthetic
archives; an interactive roundtrip with an actual ETS-authored export has not
been performed. UI wording and formatting may vary by ETS version.

Flags are independent, off when absent, and accept `true/false`, `yes/no`, `t/f`
or `1/0`. Bare `homekit` or `alexa` enables that integration. Keys are insensitive
to case and surrounding spaces. Conflicting repeats and invalid known values
stop generation with a clear error; arbitrary phrases such as `kein HomeKit`
and `alexa_backup` do not enable anything. The existing HomeKit override under
**Settings → HomeKit** takes precedence over a valid ETS flag. No new setting is
needed for Alexa: its project flag now also reaches generation from archives.

### Description Field Tags

Select a Group Address in ETS and open its properties. Put these tags in
**Description**, separated by semicolons. **Comment** is a distinct field and
supports only `ignore` here. Floor and room descriptions also support the
specified display tags. The [complete input/priority matrix](ETS_METADATA.md)
records parser fields, defaults, source references, examples and tests.

| Tag | Effect | Scope |
| --- | --- | --- |
| `name=Wohnzimmer` | Sets the displayed label; generated IDs stay unchanged. | Floor, room, generated main GA item |
| `icon=pump` | Overrides the icon. | Floor, room, main GA item |
| `semantic=Control,Water` | Replaces semantic tags; preserve the canonical spelling. | Floor, room, main GA item |
| `synonyms=Wasser,Pumpe` | Adds synonyms metadata as `Wasser, Pumpe`. | Floor, room, main GA item |
| `debug` | Sitemap visibility requires `extended_view==ON`. | Room, main GA item |
| `influx` | Adds one InfluxDB persistence entry for the generated item. | Main GA description |
| `ignore` | Excludes the GA before channel/status pairing. | GA description or comment |
| `1='Cooking',64='TV'` | Scene options become `0.0=Cooking,63.0=TV`. | Scene GA description |

`location` is not implemented and does not change location groups. Placement
comes from the building structure, naming conventions and existing settings.
Tags on consumed status/secondary GAs are not inherited by the main item;
`ignore` is handled before this pairing.

Keys and flags accept mixed case and outer spaces; values retain case.
Duplicate flags are harmless. For duplicate value tags the last value wins,
with a warning. Unknown tags/free prose have no effect. Empty known values,
empty list entries, `debug=false`, double quotes, backslashes and newlines in
rendered values are rejected. Semicolons always delimit tags. Icons accept
letters, numbers, `_`, `-`, `.`, and `:` (including existing openHAB icon sources
such as `material:favorite` or `if:mdi:lightbulb`). Scene numbers must be unique integers 1–64;
labels must be nonempty and cannot contain comma, equals, semicolon or internal
apostrophe delimiters. A scene without a mapping is omitted with a warning.

**Combined GA example:**

```text
name=Wohnzimmer;icon=pump;semantic=Control,Water;synonyms=Wasser,Pumpe;debug;influx
```

This produces label `Wohnzimmer`, icon `pump`, tags `Control` and `Water`,
synonyms `Wasser, Pumpe`, debug visibility and one persistence entry. A scene can
combine tags in either order:

```text
icon=movecontrol;1='Cooking',64='TV'
```

The metadata and Sitemap Selection preserve `Cooking`/`TV` and use zero-based
scene values. Description overrides follow device/DPT defaults and applicable
`change_metadata` rules for their supported fields; they do not activate
integrations or change KNX addresses.

After editing ETS, **save and export again**, upload the new file or rerun the
CLI, inspect Preview, logs, reports and generated staged files, then deploy.
Old JSON dumps do not pick up later ETS edits. If an item is missing, check its
DPT, communication-object link, Ignore tag and room assignment. If persistence
is missing, check `influx` in Description, not Comment; `kein_influx` has no effect.
Check the project comment and saved HomeKit override when integration metadata
is missing. A failed metadata job cannot deploy; successful export/deployment
alone does not verify physical devices.

### Reprocessing Existing Projects

Updating the application does not rewrite files already deployed to openHAB.
After upgrading, use the normal reprocess, preview and deploy flow (or regenerate
and install the CLI output) to obtain the corrected models and window rule.

- Check project flags, known description tags and scenes against the rules above.
  Previously tolerated invalid values may now fail validation; correct them in
  ETS and export again rather than bypassing validation.
- Export a single-building project if the source contains multiple buildings.
- Review saved `datapoint_mappings.DPST-1-19.semantic_info` if it still uses the
  old default `OpenState, Opening`. The shipped default is now `Status, Opening`;
  explicit saved mapping overrides are not rewritten automatically.
- Inspect generated metadata, Sitemap visibility and the textual window rule
  before deploying. For a format change, follow the
  [model migration procedure](#model-format-and-live-gateway-ip); keep manual
  openHAB files outside the generator-managed output set.

Use the deployment preview and backup/rollback flow rather than editing
generator-owned files by hand.

---

## Logic & Mappings

The generator automatically determines the OpenHAB Item type based on the **Data Point Type (DPT)** assigned in ETS.

### 1. Automatic Type Mapping (Based on DPT)

| ETS DPT                    | OpenHAB Item           | Unit/Note                                     | Semantic                 |
| :------------------------- | :--------------------- | :-------------------------------------------- | :----------------------- |
| **DPST-1-1**               | Switch                 | On/Off                                        | Control                  |
| **DPST-1-5**               | Switch                 | Alarm                                         | Alarm                    |
| **DPST-1-11**              | Switch                 | Status                                        | Measurement, Status      |
| **DPST-1-19**              | Contact                | Window/Door Contact                           | Status, Opening          |
| **DPST-1-24**              | Switch                 | Window Day/Night                              | Control                  |
| **DPST-1-100**             | Switch                 | Heating/Cooling Status                        | Measurement, Status      |
| **DPST-5-1**               | Dimmer                 | Percentage (0-100%)                           | Measurement              |
| **DPST-5-010**             | Number:Dimensionless   | HVAC Mode (Komfort/Standby/Nacht/Frostschutz) | HVAC                     |
| **DPST-7-12**              | Number:ElectricCurrent | Ampere (A)                                    | Measurement, Current     |
| **DPST-9-1**               | Number:Temperature     | Temperature (°C)                              | Measurement, Temperature |
| **DPST-9-4**               | Number:Illuminance     | Brightness (Lux)                              | Measurement, Light       |
| **DPST-9-5**               | Number:Speed           | Wind Speed (m/s)                              | Measurement, Wind        |
| **DPST-9-7**               | Number:Dimensionless   | Humidity (%)                                  | Measurement, Humidity    |
| **DPST-9-8**               | Number:Dimensionless   | Air Quality (ppm)                             | Measurement              |
| **DPST-12-1200**           | Number:Volume          | Volume (L)                                    | Measurement, Volume      |
| **DPST-13-10**             | Number:Energy          | Energy (Wh)                                   | Measurement, Energy      |
| **DPST-13-100**            | Number:Time            | Duration/Time                                 | Measurement, Duration    |
| **DPST-14-56**             | Number:Power           | Power (W)                                     | Measurement, Power       |
| **DPST-16-0** / **DPT-16** | String                 | Text/String                                   | -                        |
| **DPST-17-1**              | Number                 | Scene Number                                  | -                        |
| **DPST-19-1**              | DateTime               | Date and Time                                 | -                        |
| **DPST-20-102**            | Number:Dimensionless   | HVAC Mode (with Alexa/HomeKit)                | HVAC                     |

**Notes:**

- DPTs with "Number:X" use OpenHAB's Unit of Measurement (UoM) system
- The default window-contact tags `Status, Opening` use one semantic Point and one Property and work with both older and current openHAB tag hierarchies. Explicit saved mappings remain unchanged. If an existing `datapoint_mappings.DPST-1-19.semantic_info` still contains `OpenState, Opening`, change it to `["Status", "Opening"]` when using current openHAB: `OpenState` is now itself a Property, so the old pair is invalid.
- Some DPTs have specific Alexa/HomeKit integrations configured (e.g., Temperature, Humidity, Window Contact)
- HVAC modes (DPST-5-010, DPST-20-102) include predefined state options (Komfort=1, Standby=2, Nacht=3, Frostschutz=4)

### 2. Name-Based Detection

Some complex items require specific naming conventions to be detected correctly, as the DPT alone is not sufficient to group them properly.

#### Rollershutters

- Detects Rollershutters based on common naming patterns in the GA name.
- Combines multiple GAs:
  - **Up/Down**: "Auf/Ab", "Jalousie Auf/Ab", "Rollladen Auf/Ab" (DPST-1-8)
  - **Stop**: "Stop", "Stopp", "Lamellenverstellung / Stopp" (DPST-1-10, DPST-1-9, DPST-1-7)
  - **Absolute Position**: "absolute Position" (DPST-5-1)
  - **Status**: "Status", "Rückmeldung", "Status aktuelle Position" (DPST-5-1)
- **HomeKit metadata**: generated `WindowCovering` groups use
  `sendUpDownForExtents=true` by default, even for existing configurations without the
  key. Set `general.homekit_rollershutter_sendUpDownForExtents` to `false` to disable
  it. `general.homekit_rollershutter_stop` and
  `general.homekit_rollershutter_stopSameDirection` are independent and off by default.
  `general.homekit_enabled` (`true`/`false`) overrides the ETS project comment; when the
  key is absent the ETS setting is used. These options are available under
  **Settings → HomeKit**. The HomeKit card in the project preview also opens this tab. Real actuator behavior is only confirmed
  by a hardware test.

#### Dimmers

- Looks for a pair or trio of GAs:
  1. **Control GA**: Name ends with configured `absolut_suffix` (e.g., "Dimmen absolut", "Helligkeitswert").
  2. **Status GA**: Name ends with `status_suffix` (e.g., "Status Dimmwert", "Rückmeldung Dimmen").
  3. **Switch GA** (optional): Name ends with switch suffix (e.g., "Schalten", "Ein/Aus").
  4. **Switch Status GA** (optional): Name ends with switch status suffix (e.g., "Status Ein/Aus", "Rückmeldung").
- The generator merges these into a single OpenHAB `Dimmer` item.
- **Special metadata override** for specific dimmer types:
  - **Farbtemperatur**: Color temperature control (no Alexa/HomeKit)
  - **Lamellenposition**: Blind slat position (with Alexa TiltAngle & HomeKit support)
  - **Stellwert**: HVAC actuator value

#### Switches (Status Pairing)

- Looks for a Status GA with the same base name + `status_suffix`.
- _Example_: "Licht Küche" (Cmd) + "Licht Küche Status" (Status) → Single Switch Item with status feedback.
- **Metadata override** based on switch name:
  - **Licht**: Mapped to Light equipment with Alexa/HomeKit integration
  - **Steckdose**: Mapped to PowerOutlet
  - **Heizen**: Mapped to HVAC/Heating
  - **Audio**: Mapped to Speaker

#### Heating

- Combines heating mode GAs:
  - **Mode Control**: "Betriebsmodus", "Betriebsartvorwahl" (DPST-5-010, DPST-20-102)
  - **Mode Status**: "Status Betriebsmodus", "DPT_HVAC Mode: Reglerstatus senden" (DPST-5-010, DPST-20-102)

---

## UI Reports & Auto-Placement

The Web UI shows **reports** for unknown, partial, and completeness checks so you can quickly fix ETS naming or structure. If you prefer automatic placement, enable it in **Settings → Auto-place unknown addresses** (or set `general.auto_place_unknown = true` in `config.json`).

---

## Troubleshooting

### "Login/401 in Web UI"

- The Web UI uses HTTP Basic authentication by default. Set `auth.mode` to
  `session` to use the sign-in form and revocable browser sessions.
- Use the Web UI password you set during installation. Existing user-chosen
  passwords are preserved during migration; the shipped default is replaced.
- For new installs, open `http://127.0.0.1:8085` locally or connect through an SSH
  tunnel; LAN-wide listening requires an explicit configuration choice.
- Local development and browser tests can disable authentication with `FLASK_ENV=testing`.
  Production authentication is configured during installation.

### "My device shows as a generic Number"

- **Cause**: DPT is missing or not specific enough in ETS.
- **Fix**: Open ETS, select the Group Address, and ensure the correct "Data Type" is selected (e.g., set to "temperature (℃)" instead of just "2-byte float").

### "Dimmer not working"

- **Cause**: Naming mismatch between Control and Status GAs.
- **Fix**: Check `config.json` for `dimmer.absolut_suffix` and `dimmer.status_suffix`, and ensure your ETS names match exactly with one of the configured suffixes.

### "Rollershutter not detected"

- **Cause**: GA names don't match the expected patterns.
- **Fix**: Ensure your GAs follow common naming conventions like "Auf/Ab", "Stop", "absolute Position" or add custom suffixes to the `rollershutter` section in `config.json`.

### "Item names are too long"

- **Fix**: Add common words (like "Licht", "Steckdose", "Fensterkontakt") to the `drop_words` list in `config.json`.

### "HVAC mode not showing correct options"

- **Cause**: Wrong DPT selected in ETS.
- **Fix**: Use DPST-5-010 or DPST-20-102 for heating modes. These DPTs have predefined options (1=Komfort, 2=Standby, 3=Nacht, 4=Frostschutz).

### "Units not displaying correctly"

- **Cause**: Unit of Measurement (UoM) not configured or DPT doesn't specify units.
- **Fix**: Use specific DPTs like DPST-9-1 for temperature, DPST-14-56 for power, etc. Generic DPTs (like 9.xxx without subtype) may not include units.
