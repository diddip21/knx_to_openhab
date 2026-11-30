"""Generate one public catalog fixture in a fresh process, without touching live files."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def generate(source: Path, target: Path, output_format: str, measure_memory=False):
    # Import only after the caller has selected isolated KNXOH_* paths.
    from xknxproject import XKNXProj

    import ets_to_openhab as generator
    import knxproject_to_openhab as reader
    from config import config
    from openhab_yaml import validate_model

    started = time.monotonic()
    if measure_memory:
        import tracemalloc

        tracemalloc.start()
    project = (
        json.loads(source.read_text(encoding="utf-8"))
        if source.suffix == ".json"
        else XKNXProj(source, language="de-DE").parse()
    )
    building = reader.create_building(project)
    addresses = reader.get_addresses(project)
    house = reader.put_addresses_in_building(building, addresses, project)
    generator.floors = house[0]["floors"]
    generator.all_addresses = addresses
    generator.GWIP = reader.get_gateway_ip(project)
    generator.B_HOMEKIT = reader.resolve_homekit_mode(project, config.get("general"))
    generator.B_ALEXA = reader.is_alexa_enabled(project)
    generator.PRJ_NAME = house[0]["name_long"]
    # Explicitly reset every mutable generation accumulator.
    for name in (
        "used_addresses",
        "export_to_influx",
        "FENSTERKONTAKTE",
        "partial_dimmers",
        "partial_unknowns",
    ):
        setattr(generator, name, [])
    generator.equipments = {}
    items, sitemap, things, model = generator.gen_building(include_yaml_model=True)
    validate_model(model)
    paths = {
        "items_path": "items/knx.items",
        "things_path": "things/knx.things",
        "sitemaps_path": "sitemaps/knx.sitemap",
        "yaml_path": "yaml/knx.yaml",
        "influx_path": "persistence/influxdb.persist",
        "fenster_path": "rules/fenster.rules",
    }
    configuration = {**config, "output_format": output_format, "openhab_path": str(target)}
    configuration.update({key: str(target / value) for key, value in paths.items()})
    target.mkdir(parents=True, exist_ok=True)
    generator.export_output(
        items,
        sitemap,
        things,
        configuration=configuration,
        yaml_model=model,
        include_private_persistence=False,
    )
    (target / "model.json").write_text(
        json.dumps(model, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    metrics = {
        "seconds": time.monotonic() - started,
        "group_addresses": len(project["group_addresses"]),
        "items": len(model["items"]),
        "things": len(model["things"]),
        "channels": sum(len(thing.get("channels", {})) for thing in model["things"].values()),
        "links": sum(bool(item.get("channel")) for item in model["items"].values()),
        "unused_addresses": len(generator.all_addresses),
    }
    if measure_memory:
        metrics["peak_traced_bytes"] = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    (target / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(metrics), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("target", type=Path)
    parser.add_argument("--format", choices=("legacy", "yaml"), default="legacy")
    parser.add_argument("--measure-memory", action="store_true")
    args = parser.parse_args()
    generate(args.source.resolve(), args.target.resolve(), args.format, args.measure_memory)
