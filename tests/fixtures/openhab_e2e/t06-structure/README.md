# t06-structure

Four rooms/two floors with Unicode/umlaut/ss labels and stable identifier normalization.
Two separate rooms use `name=identische anzeige` on a temperature GA: matching
display labels must keep distinct Item IDs and room memberships.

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
