# t03-metadata

Four HomeKit/Alexa flag combinations in parser dumps plus GA tags, scenes and contacts.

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
