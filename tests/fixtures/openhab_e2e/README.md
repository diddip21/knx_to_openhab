# Public synthetic ETS/openHAB acceptance catalog (#93)

All buildings, devices, addresses and manufacturer records here are invented by
`build_catalog.py`. No data was copied from Charne, customer exports or ETS's
manufacturer database. The fixture sources use the repository's license. The
XML uses the ETS 5.7 schema namespace `/project/20`; these are parser-compatible
test archives, not certified or signed exports made with ETS. `P-0001.signature`
is an explicit synthetic parser marker, not a certificate or a real signature.
Only the documentation network gateway **192.0.2.1:3671** is used. No KNX hardware,
HomeKit device, Alexa account or cloud service is contacted.

## Cases and independent expectations

| ID | Data | Covered contract |
| --- | --- | --- |
| T01 | 15 GAs, actual `.knxproj` and matching parser JSON | Real ZIP/XML/hardware/application parser, building/floor/room/device/CO/GA/DPT graph; switch, dimmer, shutter, HVAC and temperatures |
| T02 | 45 GAs, three rooms, two floors | Complete switch/status, dimmer value/status/switch/status/relative, shutter travel/stop/position/status, HVAC mode/status, current/setpoint temperatures |
| T03 | 22 GAs, four project-flag dumps | Independent HomeKit/Alexa flags, default shutter extents from #89, mappings/overrides, icon/semantic/name/synonyms/debug/ignore/influx, contacts and scenes |
| T04 | Two versions of one invented house | Added/removed/renamed GAs, changed DPT/configuration, stale Item/Channel/Link detection, A→A→B→A, Legacy→YAML→Legacy, exact backups and rollback |
| T05 | Contacts in two rooms, scene DPT 17.001, illuminance, text | Multiple window rules and room/equipment memberships, zero-based scene options and labels; configured DPT mappings |
| T06 | Four rooms/two floors and Unicode names; separate two-level archive | Umlaut/ß identifier normalization, Unicode and identical labels in separate rooms, parser address representations and stable output |
| T07 | Separate negative inputs | Unsupported extension, damaged archive, invalid JSON, absent/invalid GAs or locations, colliding generated names, encrypted ETS6; failed jobs cannot deploy |
| T08 | 180 GAs, 12 rooms/two floors | Mixed reference house, all functions in T02, deterministic model/counts and bounded generation time |
| T09 | 1,200 GAs, 40 devices/40 rooms/two floors | Scheduled load tier, 30 COs per device, repeated generation/deploy, runtime convergence with the same full REST/log oracle |
| T10 | No real exports committed | Optional later verification requires explicit owner release and anonymization; #93 remains the tracking entry |

Each valid directory has a committed `expected.json`: exact Items (type, label,
icon, groups, tags, metadata), Things, channel UIDs/types/configuration, exact
Item→Channel links, object counts, sitemap model and legacy file hashes. Tests
never create these expected results from their current actual output. Independent
functional assertions verify channel GA/DPT strings, flags, scenes, persistence
and window rules in addition to the snapshots. Parser JSON differs from a parser
run only by the omitted environment-specific `info.xknxproject_version` field.
The committed parser reference was generated with **xknxproject 3.12.0**, as used
by CI. Install current requirements before rebuilding; newly added/changed parser
fields deliberately fail the snapshot comparison and require explicit review.

`catalog.json` is the public allowlist. The runtime runner does not accept an
arbitrary customer project path. Generated jobs, REST comparisons, incremental
log reports and assertion traces are safe to archive because every input is
synthetic. Do not expand artifact collection to arbitrary host files, sessions,
environment variables, credentials or existing real project fixtures.

## Syntax and deliberate scope boundaries

Names include `=EG +RM1` location prefixes. Device functions use the current
`config.json` suffixes; communication objects have explicit DPTs and read/write/
transmit flags. GA description tags are semicolon-separated. Example:
`icon=pump;semantic=control;name=pumpe;synonyms=wasser,pumpe;influx;debug`.
Scenes use `1='kochen',2='fernsehen'` with DPT 17.001. `ignore` is a separate GA.
GA keys accept case/outer whitespace; values now preserve their spelling.
Current fixtures retain their original lowercase values for byte compatibility.
The input/priority contract and deliberate invalid-input policies are documented
in [ETS_METADATA.md](../../../docs/ETS_METADATA.md).

Project flags in `flags-00.json` … `flags-11.json` still cover all four combinations.
`flags-11.knxproj` additionally carries the documented
`ProjectInformation.Comment="homekit=true;alexa=true"` attribute and is included in
the real openHAB runtime catalog. xknxproject 3.12 itself omits this field; the
application supplements it through the library's existing container reader.
Separate production-reader tests include password-protected and RTF variants.
The official KNX schema and ETS help are referenced in the matrix; these synthetic
archives do not claim an interactive ETS UI export or certified manufacturer data.
Ignored GAs are now excluded before pairing, so T03 has zero unused addresses
instead of reporting its ignored GA as unused; entities and existing output
hashes remain unchanged.

T02/T05 cover supported shutter position and HVAC mode/temperature outputs.
Lamella-specific characteristics, full thermostat accessory completeness, every
manufacturer/ETS version, multi-building generation, every possible metadata
override and contradictory/unknown metadata policy are not claimed here. The
broader metadata/device inventory is tracked in #90. Multiple-building behavior
and coverage are tracked in [#142](https://github.com/diddip21/knx_to_openhab/issues/142).
The separate [#80](https://github.com/diddip21/knx_to_openhab/issues/80) refactor
must preserve behavior and does not implement multiple-building support.
No real device behavior is inferred from software tests.

The contact default uses `Status` (Point) and `Opening` (Property), a combination
valid in both the older and current openHAB semantic hierarchies. The runtime
test exposed the former `OpenState, Opening` pair as two Properties in current
openHAB. Explicit user mapping overrides remain unchanged and have a separate
regression test.
The structured YAML metadata keeps unquoted HomeKit `sendUpDownForExtents`,
`stop` and `stopSameDirection` values as Booleans, matching the real DSL provider.
Quoted values and unrelated parameters keep their existing string behavior.
REST mutation tests reject numeric 0/1 in place of false/true, as well as a
Boolean accidentally used for the numeric HomeKit instance.
Debug visibility uses the native YAML sitemap `visibility` field with
`item`/`operator`/`argument` rules for rooms and individual widgets. These differ
from REST widget DTO fields; regression tests cover both generated paths, all
six comparison operators and malformed expressions. The actual openHAB YAML
parser remains the runtime compatibility check.

## Rebuild and validate

The negative encrypted ETS6 archive uses a public password
`synthetic-catalog-password` and a fixed, explicitly public encryption salt solely
to make invented test data reproducible. Tests verify missing/wrong passwords
fail, and the real Web upload accepts the correct password. This is not an
example of protecting real data. Unknown DPTs retain the existing omission
behavior: a separate regression proves supported sibling GAs survive.
Used parser-dump GAs are validated before generation: supported two-level fields
must fit 0–31/0–2047 and three-level fields 0–31/0–7/0–255. Negative tests cover
overflow, negative components, malformed layouts and non-string values; positive
boundary cases retain their original representation. `1/0/256` is a separate
HTTP/runtime negative fixture, so corrupt addresses cannot pass staging/deploy.

The load regression measures peak traced Python allocations during parsing and
generation (under 512 MiB) and wall time (under 45 seconds), twice in fresh
processes. These are generous regression budgets, not a hardware benchmark or
an operating-system RSS guarantee.

```bash
python tests/fixtures/openhab_e2e/build_catalog.py --check
pytest -q tests/test_ets_catalog.py tests/test_openhab_catalog_guards.py
```

`build_catalog.py` creates the archives and JSON dumps deterministically, with
fixed ZIP metadata and no timestamps/random IDs in content. To update sources:

```bash
python tests/fixtures/openhab_e2e/build_catalog.py
python tests/smoke/record_catalog_expectations.py --accept-output-changes
```

The second command is an explicit maintenance operation, never part of CI.
Review semantic changes and hash changes, check the independent assertions and
run real runtime acceptance before accepting a new oracle. Merely recording
current generator behavior is not evidence that it is correct.

## Runtime CI contract

`.github/workflows/openhab-catalog.yml` provisions a disposable Debian 13 VM,
Java 21, official matching openHAB/openhab-addons 5.2 packages, and this exact
checkout using the actual installer and unprivileged systemd application user.
Every case uses authenticated production HTTP upload, generation, staging and
deploy endpoints. The runtime checks all declared fields, exact owned link pairs,
removed objects, siblings in saved configuration and unchanged unmanaged files.
OFFLINE is allowed only for the manifest's named bridge connection/device bridge
states; configuration errors never count as successful loading.

Cases run in Legacy → YAML → Legacy groups to limit service interruptions. Every
source gets generation, repeated deployment and rollback in both formats. Before
rollback the runner changes managed bytes and an unmanaged file, proving actual
restoration and preservation respectively. Dedicated cross-format rollbacks
exercise both provider directions, and the A/B scenario restores changed models
as well as checking fresh B → A generation.

When installer-registered managed model files change between DSL and YAML, deployment and
rollback pause an already-running systemd openHAB service, write the selected
format, then start it again. This is necessary because an emptied DSL Things
file does not reliably unload the old provider's cached Things in openHAB 5.2.
Same-format deployments remain live reloads. Stopped/absent services stay stopped;
development hosts without systemctl retain file-only operation. Write/start
failures restore the original bytes before recovery startup. The installer
sudoers policy allows start/stop only for the fixed `openhab.service`, with no
new directory write access. Existing installations need the updated policy via
the installer/permission repair before a running-service format switch.
Automatic host control additionally requires the protected installer marker to
match the exact output root. Temporary/unregistered destinations retain file-only
operation even on hosts with a running openHAB service. Tests reject mismatched,
non-root-owned, writable or symlinked registration files/directories.

Both `openhab.log` and `events.log` are checked from byte/inode baselines on every
poll. POSIX descriptors preserve the old log even if startup rotation compresses
or unlinks it. Missing logs, lost segments, additional rotations within one phase,
truncation, parser errors, unexpected ERROR/FATAL and model load failures fail.
Only the exact handshake timeout for 192.0.2.1:3671 is accepted as an expected
ERROR; other KNX errors still fail. Empty-model WARN messages are accepted only
for explicitly inactive model files (or an optional empty window-rule file),
after verifying those files are actually empty. These warnings and unrelated
startup warnings are reported separately. Invalid active models and duplicate
providers remain failures.
A successful poll must continue to match the complete REST oracle and clean
logs through an eight-second watcher window. Waiting alone cannot pass a phase.
Before an intentional format-switch service cycle, the runner observes a fresh
known gateway timeout together with the exact gateway's OFFLINE/COMMUNICATION_ERROR
state. This avoids cancelling an in-flight synthetic handshake during shutdown;
InterruptedException remains an unexpected ERROR. Idle-wait observations and
the timeout witness are archived, and missing evidence fails after 90 seconds.

Short cases run for PRs. Medium/load tiers run in the scheduled matrix or through
manual dispatch. The VM always copies diagnostics back, and a separate final
step enforces both its exit marker and completed success report; missing reports
or a failed VM cannot produce green CI. Infrastructure/package availability
failures remain failures rather than silently skipping runtime acceptance.
