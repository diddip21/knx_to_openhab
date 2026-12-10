# Runtime CI lifecycle evidence (#155)

The catalog runs in an isolated Debian 13 VM, with the current matching openHAB
5.2 runtime/addons packages selected from the stable package repository. These
controls affect only the acceptance VM. Application generation, HTTP deployment,
backup/rollback, systemd service management and production defaults are unchanged.

## Observed failures and component ownership

The original failures remain failures, without log suppression or rewritten
baselines:

- Run [47711554133, attempt 1](https://github.com/diddip21/knx_to_openhab/actions/runs/47711554133/attempts/1),
  artifact 16012604751: KNX 5.2.5 could not be represented by the Karaf resolver.
- Run [47716187444, attempt 1](https://github.com/diddip21/knx_to_openhab/actions/runs/47716187444/attempts/1),
  artifact 16015492763: the same error affected the RFC2217 transport bundle.
- Both logs also contain missing Equinox `cache/org.eclipse.osgi/*/0/bundleFile`
  files. Old artifacts retained only log tails, so neither the original cache
  writer/deleter nor package checksums can be reconstructed conclusively.
- [Karaf 4.4.11 SubsystemResolver, lines 178-179](https://github.com/apache/karaf/blob/karaf-4.4.11/features/core/src/main/java/org/apache/karaf/features/internal/region/SubsystemResolver.java#L178)
  builds the resource from **live bundle headers**. The error does not by itself
  prove that the downloaded JAR has a version-1 manifest. Felix defaults an absent
  header to 1. The cache loss is a concrete witness; its ultimate cause in those
  historical runs remains an inference.
- Run [47711554133, attempt 2](https://github.com/diddip21/knx_to_openhab/actions/runs/47711554133/attempts/2),
  artifact 16014648060: a STOPPED event reached Pax Web's asynchronous executor
  after termination during `cross-rollback-to-legacy`.
  [Pax Web 8.0.35 WebContainerManager](https://github.com/ops4j/org.ops4j.pax.web/blob/web-8.0.35/pax-web-spi/src/main/java/org/ops4j/pax/web/service/spi/util/WebContainerManager.java#L158)
  unregisters its listener and shuts down the pool; the unsynchronized
  `bundleChanged()` callback submits to that pool. The source and stack identify
  this upstream shutdown race. No upstream fix is claimed.

## Confirmed cold-start metadata collision

[Diagnostic run 47932233025](https://github.com/diddip21/knx_to_openhab/actions/runs/47932233025)
(artifact 16109404653) traced the unchanged pre-fix startup script from dev
3374e7f. No model or cache damage was injected. The tracer changes scheduling.
The [committed evidence excerpt](evidence/issue-155-cache-overlap.json) contains
source hashes, Main-PID observations, thread-to-process mapping and exact syscalls:

| UTC on 2026-12-07 | JVM / thread | Observed operation |
| --- | --- | --- |
| 22:18:47.358599 | regular Main 10038 observed | Bootstrap Main 10290 has not finished |
| 22:18:50.404673 | regular 10038 / 11211 | Persists `framework.info.18` |
| 22:18:50.900987 | bootstrap 10290 / 10318 | Persists its own `framework.info.19` |
| 22:18:50.907486 | bootstrap 10290 / 10318 | Deletes the regular JVM's `framework.info.18` |

Both JVMs also replace the shared `.manager/.fileTable` metadata. This directly
proves the cold-start cache-index collision: a start-level marker of 0 is not a
process-exit barrier. The bootstrap process is still persisting/cleaning its cache
when the regular process begins. The sample subsequently loses admin readiness.
This is more specific than assuming a bad downloaded JAR. The exact missing
`*/0/bundleFile` path from the older failures cannot be reconstructed retroactively;
no such individual-file unlink was captured in this sample.

## Controlled VM startup

[The openHAB 5.2.5 launcher](https://github.com/openhab/openhab-distro/blob/5.2.5/distributions/openhab/src/main/resources/bin/karaf#L383)
starts a temporary JVM for a missing Equinox cache, requests its stop, waits for
an openHAB start-level marker of 0, and then starts the regular JVM. A start-level
marker does not prove process exit. Its `run()` calls the helper without forwarding
arguments, so selecting `server` alone cannot bypass it.

Before the first start in a fresh VM, `runtime_lifecycle prepare` creates an empty,
openhab-owned Equinox cache directory. This selects the launcher's existing-cache
path; Equinox populates the empty cache normally in the one systemd-owned JVM.
An existing cache is rejected, never cleared or repaired. There is no package,
launcher or JVM bytecode patch. This is a deliberate CI environment workaround,
not advice to clear or modify a user's installation.

Only openHAB's FeatureInstaller provisions addons.cfg. The concurrent manual
`feature:install` has been removed. The startup observer establishes a log baseline
**before** starting openHAB, checks both complete incremental logs while waiting,
first requires public read-only binding readiness to remain stable for 30 seconds,
then uses the supported admin signup and requires authenticated binding readiness
to remain stable for another 30 seconds. This avoids starting auth servlet/DS
initialization while the add-on installer still refreshes REST services. Runs on
66dd6e7 exposed a Felix SCR/Pax Web `ungetService` lock failure at that early
startup boundary (artifact 16108652631); it remains a failed run, not an allowed
startup error. Public readiness is never accepted as authentication evidence. Observed Java Main PIDs are retained; multiple
concurrent Main JVMs fail immediately.

## Controlled VM shutdown

Before a real cross-format deploy or rollback, the existing synthetic-gateway
idle witness is still required. While the framework is otherwise quiet, the VM
then stops active Pax Web extenders with Karaf's supported `bundle:stop -t`.
The resulting Resolved state is checked. The transient flag retains automatic
start on the next real systemd start. Missing bundles, command errors or a failed
state transition fail the phase. The application still performs its real HTTP
operation and systemd stop/start; REST objects, links, exact bytes and unmanaged
files are checked afterwards.

This avoids racing the extender listener teardown with the simultaneous framework
shutdown. It is an explicit test-environment workaround for the identified Pax
Web race, not a production lifecycle fix. The phase log baseline covers extender
stop, systemd shutdown and restart without any reset or allowlist exception.

## Diagnostics and completion limits

`runtime-before-start.json`, `runtime-ready.json` and `runtime-exit.json` record
package versions, launcher/KAR/cache SHA-256 identities, cache bundle headers,
systemd invocation/PID/state and timeouts. `cold-cache.json`, `readiness.json`,
`startup-logs.json` and `*-runtime-stop.json` record the actual lifecycle witnesses.
Full application logs, rotated log files and unit journals are preserved at exit
rather than the previous 300/160-line tails. The host workflow requires all three
inventories, successful startup/readiness and stop witnesses; failed diagnostic
collection cannot yield a green job merely because the application phases passed. No authentication databases or user projects are copied.

Repeated independent VM runs on the same head must complete all 92 catalog phases,
both cross-format rollback directions and negative inputs. Existing strict log
mutations, REST/link oracles, managed bytes, full backups and unmanaged-file checks
remain mandatory. Successful repetitions show the workaround works in those VMs;
they do not prove an upstream repair or reconstruct every historical missing
bundleFile. The diagnosed collision and the independent Pax Web shutdown race
remain explicitly distinguished from those historical per-file limits.
