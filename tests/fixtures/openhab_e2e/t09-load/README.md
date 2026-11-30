# t09-load

1200 GAs over 40 distinct physical device instances and 40 rooms/two floors,
with 30 linked communication objects per device, reserved for the load tier of runtime CI.

Fully synthetic data, created by [`../build_catalog.py`](../build_catalog.py);
repository license, ETS XML schema 20 (ETS 5.7 style), not an actual ETS-authored
or certified manufacturer export. No customer or personal data. Gateway:
192.0.2.1:3671, intentionally unreachable documentation network.

See the [catalog guide](../README.md) for supported field/tag syntax, parser
version normalization, known scope boundaries and regeneration commands.
`expected.json` defines the concrete expected runtime entities/counts and allowed
OFFLINE states. Archives and their matching JSON dumps use fixed public IDs.

Negative/error cases live separately in `../t07-invalid`; every accepted upload
there must end as a failed job and remain undeployable.
