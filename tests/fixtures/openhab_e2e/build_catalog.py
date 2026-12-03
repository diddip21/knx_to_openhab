"""Reproducible, entirely invented ETS XML/ZIP and parser-dump fixtures for #93.

No ETS installation, manufacturer database, real building or customer export is
used. Archive members have fixed ordering, permissions and DOS epoch timestamps.
Run with --check in CI; updating runtime expectations is deliberately separate.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZIP_STORED, ZipFile, ZipInfo

import pyzipper
from xknxproject import XKNXProj

HERE = Path(__file__).resolve().parent
NS = "http://knx.org/xml/project/20"
APP = "M-FFFF_A-0001-01-0000"
PROJECT = "P-0001"
GATEWAY = "192.0.2.1"
PUBLIC_PASSWORD = "synthetic-catalog-password"


def json_bytes(value):
    """One entity per line keeps even the 1,200-GA oracle reviewable."""

    def lines(node, indent=0, collection=""):
        prefix = " " * indent
        if isinstance(node, dict) and node:
            result = ["{"]
            for index, (key, child) in enumerate(node.items()):
                heading = " " * (indent + 2) + json.dumps(key, ensure_ascii=False) + ": "
                if collection in {"items", "channels", "group_addresses", "communication_objects"}:
                    rendered = [json.dumps(child, ensure_ascii=False)]
                else:
                    rendered = lines(child, indent + 2, key)
                result.append(heading + rendered[0])
                result.extend(rendered[1:])
                if index < len(node) - 1:
                    result[-1] += ","
            result.append(prefix + "}")
            return result
        if isinstance(node, list) and any(isinstance(child, dict) for child in node):
            result = ["["]
            for index, child in enumerate(node):
                rendered = lines(child, indent + 2)
                result.append(" " * (indent + 2) + rendered[0])
                result.extend(rendered[1:])
                if index < len(node) - 1:
                    result[-1] += ","
            result.append(prefix + "]")
            return result
        return [json.dumps(node, ensure_ascii=False)]

    return ("\n".join(lines(value)) + "\n").encode("utf-8")


def element(parent, tag, **attributes):
    return ET.SubElement(parent, tag, {key: str(value) for key, value in attributes.items()})


def xml_bytes(root):
    root.set("xmlns", NS)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def archive_bytes(members):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=ZIP_STORED) as archive:
        for name, content in sorted(members.items()):
            info = ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, content)
    return stream.getvalue()


def protected_archive(members):
    """Real ETS6-style AES container, with a deliberately public fixed salt.

    This deterministic encryption is ONLY for invented public test data. Never
    use this builder or its salt/password for protecting actual information.
    """
    password = base64.b64encode(
        hashlib.pbkdf2_hmac(
            "sha256", PUBLIC_PASSWORD.encode("utf-16-le"), b"21.project.ets.knx.org", 65536, 32
        )
    )
    stream = io.BytesIO()
    outer = {}
    with patch(
        "pyzipper.zipfile_aes.Random.new", return_value=io.BytesIO(b"public-test-salt!" * 4)
    ):
        with pyzipper.AESZipFile(
            stream, "w", compression=ZIP_STORED, encryption=pyzipper.WZ_AES
        ) as archive:
            archive.setpassword(password)
            for name, content in sorted(members.items()):
                if name.endswith(".xml"):
                    content = content.replace(NS.encode(), NS.replace("/20", "/21").encode())
                if name.startswith(PROJECT + "/"):
                    info = pyzipper.zipfile_aes.AESZipInfo(
                        name.split("/", 1)[1], date_time=(1980, 1, 1, 0, 0, 0)
                    )
                    info.create_system = 3
                    info.external_attr = 0o100644 << 16
                    archive.writestr(info, content)
                else:
                    outer[name] = content
    outer[PROJECT + ".zip"] = stream.getvalue()
    return archive_bytes(outer)


def records(kind="basic", rooms=2, version="a"):
    """Entries describe CO groups, not generated openHAB objects/expectations."""
    result = []

    def add(room, device, function, dpt, status=False, description=""):
        index = len(result) + 1
        floor = "EG" if room <= max(1, rooms // 2) else "OG"
        result.append(
            {
                "id": index,
                "room": room,
                "floor": floor,
                "device": device,
                "function": function,
                "dpt": dpt,
                "status": status,
                "name": f"={floor} +RM{room} {device}:({function})",
                "description": description,
                "address": (1 << 11) + index,
            }
        )

    for room in range(1, rooms + 1):
        suffix = f"{room:02}"
        if kind == "load":
            for number in range(30):
                add(room, f"Messwert{suffix}_{number:02}", "Ist Temperatur", "9-1", True)
            continue
        for device, channels in (
            ("Licht" + suffix, [("Schalten", "1-1", False), ("Status", "1-1", True)]),
            (
                "Dimmen" + suffix,
                [
                    ("Dimm Wert", "5-1", False),
                    ("Status Dimmwert", "5-1", True),
                    ("An/Aus", "1-1", False),
                    ("Status Ein/Aus", "1-1", True),
                    ("relativ Dimmen", "3-7", False),
                ],
            ),
            (
                "Jalousie" + suffix,
                [
                    ("Jalousie Auf/Ab", "1-8", False),
                    ("Stop", "1-10", False),
                    ("absolute Position", "5-1", False),
                    ("Status aktuelle Position", "5-1", True),
                ],
            ),
            (
                "Heizen" + suffix,
                [("Betriebsartvorwahl", "20-102", False), ("Status Betriebsmodus", "20-102", True)],
            ),
            ("Temperatur" + suffix, [("Ist Temperatur", "9-1", True)]),
            ("Solltemperatur" + suffix, [("Soll Temperatur", "9-1", False)]),
        ):
            if version == "b" and device.startswith("Dimmen"):
                continue
            for function, dpt, status in channels:
                add(room, device, function, dpt, status)
        if version == "b":
            add(room, "Feuchte" + suffix, "Messwert", "9-7", True)
            # Same GA position as A, changed name and DPT in addition to additions/removals.
            result[-2]["dpt"] = "9-7"
            result[-2]["name"] = f"={result[-2]['floor']} +RM{room} FeuchteSoll{suffix}"
        if kind in ("metadata", "special", "structure"):
            add(room, "Fenster" + suffix, "Kontakt", "1-19", True)
            add(room, "FensterZwei" + suffix, "Kontakt", "1-19", True)
            add(room, "Szenen" + suffix, "Aufruf", "17-1", description="1='kochen',2='fernsehen'")
            add(room, "Helligkeit" + suffix, "Messwert", "9-4", True)
            add(room, "Text" + suffix, "Anzeige", "16-0", True)
        if kind == "metadata":
            add(
                room,
                "Pumpe" + suffix,
                "Schalten",
                "1-1",
                description="icon=pump;semantic=control;name=pumpe;synonyms=wasser,pumpe;influx;debug",
            )
            add(room, "Ignoriert" + suffix, "Schalten", "1-1", description="ignore")
    return result


def project_members(entries, *, two_level=False, per_room_devices=False):
    master = ET.Element("KNX")
    data = element(master, "MasterData")
    element(element(data, "Manufacturers"), "Manufacturer", Id="M-FFFF", Name="Synthetic")
    element(element(data, "ProductLanguages"), "Language", Identifier="de-DE")
    meta = ET.Element("KNX", CreatedBy="Synthetic test builder", ToolVersion="1.0")
    project = element(meta, "Project", Id=PROJECT)
    element(
        project,
        "ProjectInformation",
        Name="Synthetic Catalog",
        GroupAddressStyle="TwoLevel" if two_level else "ThreeLevel",
        Guid="00000000-0000-0000-0000-000000000001",
    )
    root = ET.Element("KNX")
    installation = element(
        element(
            element(element(root, "Project", Id=PROJECT), "Installations"), "Installation", Id="I-1"
        ),
        "Topology",
    )
    line = element(
        element(installation, "Area", Address=1, Name="Test area"),
        "Line",
        Address=1,
        Name="Test line",
        MediumTypeRefId="MT-0",
    )
    refs = {}
    for number in sorted({entry["room"] for entry in entries}) if per_room_devices else [1]:
        device = element(
            line,
            "DeviceInstance",
            Id=f"D-{number}",
            Address=number,
            Name=f"Test device {number}" if per_room_devices else "Test device",
            Description=GATEWAY if number == 1 else "Synthetic temperature inputs",
            ProductRefId="M-FFFF_P-1" if number == 1 else "M-FFFF_P-2",
            Hardware2ProgramRefId="M-FFFF_H-1_HP-1",
        )
        refs[number] = element(device, "ComObjectInstanceRefs")
    install = root.find("./Project/Installations/Installation")
    locations = element(install, "Locations")
    building = element(
        locations,
        "Space",
        Id="B-1",
        Type="Building",
        Name="Testhaus",
        Description="Entirely invented test building",
    )
    floors = {}
    for entry in entries:
        floor_name = entry["floor"]
        if floor_name not in floors:
            floors[floor_name] = element(
                building,
                "Space",
                Id=f"F-{len(floors)}",
                Type="Floor",
                Name=f"={floor_name}",
                Description=floor_name,
            )
    for room in sorted({entry["room"] for entry in entries}):
        first = next(entry for entry in entries if entry["room"] == room)
        space = element(
            floors[first["floor"]],
            "Space",
            Id=f"R-{room}",
            Type="Room",
            Name=f"+RM{room}",
            Description=f"Test room {room}",
        )
        # A physical actuator appears in exactly one space, although its
        # channels serve GAs explicitly assigned to several logical rooms.
        if room == 1 or per_room_devices:
            element(space, "DeviceInstanceRef", RefId=f"D-{room}" if per_room_devices else "D-1")
    ranges = element(element(install, "GroupAddresses"), "GroupRanges")
    main = element(ranges, "GroupRange", Name="=EG", RangeStart=2048, RangeEnd=4095)
    middle_groups = {}
    if not two_level:
        for middle in sorted({entry["address"] >> 8 & 7 for entry in entries}):
            start = 2048 + middle * 256
            middle_groups[middle] = element(
                main, "GroupRange", Name=f"+RM{middle + 1}", RangeStart=start, RangeEnd=start + 255
            )
    hardware = ET.Element("KNX")
    manufacturer = element(element(hardware, "ManufacturerData"), "Manufacturer", RefId="M-FFFF")
    hw = element(
        element(manufacturer, "Hardware"),
        "Hardware",
        Id="M-FFFF_H-1",
        Name="Synthetic KNX interface",
    )
    element(
        element(hw, "Products"),
        "Product",
        Id="M-FFFF_P-1",
        Text="KNX IP Interface",
        OrderNumber="SYNTHETIC",
    )
    if per_room_devices:
        element(
            hw.find("Products"),
            "Product",
            Id="M-FFFF_P-2",
            Text="Synthetic temperature inputs",
            OrderNumber="SYNTHETIC-INPUT",
        )
    element(
        element(element(hw, "Hardware2Programs"), "Hardware2Program", Id="M-FFFF_H-1_HP-1"),
        "ApplicationProgramRef",
        RefId=APP,
    )
    application = ET.Element("KNX")
    program = element(application, "ApplicationProgram", Id=APP)
    objects = element(element(program, "Static"), "ComObjectTable")
    object_refs = element(program, "ComObjectRefs")
    for entry in entries:
        index = entry["id"]
        group = main if two_level else middle_groups[entry["address"] >> 8 & 7]
        element(
            group,
            "GroupAddress",
            Id=f"{PROJECT}_GA-{index}",
            Address=entry["address"],
            Name=entry["name"],
            Description=entry["description"],
            DatapointType="DPST-" + entry["dpt"],
        )
        element(
            refs[entry["room"] if per_room_devices else 1],
            "ComObjectInstanceRef",
            RefId=f"O-{index}_R-1",
            Links=f"GA-{index}",
            ChannelId=f"CH-{entry['room']}-{entry['device']}",
        )
        element(
            objects,
            "ComObject",
            Id=f"{APP}_O-{index}",
            Name=entry["device"],
            Number=index,
            Text=entry["device"],
            FunctionText=entry["function"],
            ObjectSize={
                1: "1 Bit",
                3: "4 Bit",
                5: "1 Byte",
                9: "2 Bytes",
                16: "14 Bytes",
                17: "1 Byte",
                20: "1 Byte",
            }[int(entry["dpt"].split("-")[0])],
            DatapointType="DPST-" + entry["dpt"],
            ReadFlag="Enabled" if entry["status"] else "Disabled",
            WriteFlag="Disabled" if entry["status"] else "Enabled",
            CommunicationFlag="Enabled",
            TransmitFlag="Enabled" if entry["status"] else "Disabled",
            UpdateFlag="Disabled",
            ReadOnInitFlag="Disabled",
        )
        element(object_refs, "ComObjectRef", Id=f"{APP}_O-{index}_R-1", RefId=f"{APP}_O-{index}")
    return {
        "knx_master.xml": xml_bytes(master),
        f"{PROJECT}.signature": b"Synthetic parser marker; not a real signature.\n",
        f"{PROJECT}/project.xml": xml_bytes(meta),
        f"{PROJECT}/0.xml": xml_bytes(root),
        "M-FFFF/Hardware.xml": xml_bytes(hardware),
        f"M-FFFF/{APP}.xml": xml_bytes(application),
    }


def normalize_parser(project):
    """Only the installed parser's version is environment-dependent."""
    project["info"].pop("xknxproject_version", None)
    return project


def build(target=HERE, check=False):
    specs = [
        ("t01-parser", "basic", 1, "a"),
        ("t02-functions", "basic", 3, "a"),
        ("t03-metadata", "metadata", 1, "a"),
        ("t04-changes", "basic", 2, "a"),
        ("t04-changes", "basic", 2, "b"),
        ("t05-special", "special", 2, "a"),
        ("t06-structure", "structure", 4, "a"),
        ("t06-two-level", "basic", 1, "a"),
        ("t08-medium", "basic", 12, "a"),
        ("t09-load", "load", 40, "a"),
    ]
    import tempfile

    def save(path, content):
        if check:
            if not path.is_file() or path.read_bytes() != content:
                raise AssertionError(f"Stale synthetic fixture: {path}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)

    with tempfile.TemporaryDirectory() as temporary:
        for name, kind, rooms, version in specs:
            entries = records(kind, rooms, version)
            if name == "t06-structure":
                for entry in entries:
                    entry["name"] = entry["name"].replace("Temperatur", "Größe ÄÖÜ ß")
                    if entry["room"] in (1, 2) and entry["function"] == "Ist Temperatur":
                        entry["description"] = "name=identische anzeige"
            archive = archive_bytes(
                project_members(
                    entries,
                    two_level=name == "t06-two-level",
                    per_room_devices=name == "t09-load",
                )
            )
            temp_archive = Path(temporary) / "project.knxproj"
            temp_archive.write_bytes(archive)
            project = normalize_parser(XKNXProj(temp_archive, language="de-DE").parse())
            save(target / name / f"project-{version}.knxproj", archive)
            save(target / name / f"project-{version}.json", json_bytes(project))
        # Retain dump combinations, and exercise the standard XML attribute
        # through the application's metadata supplement in the runtime catalog.
        source = json.loads((target / "t03-metadata/project-a.json").read_bytes())
        for homekit in (False, True):
            for alexa in (False, True):
                source["info"][
                    "comment"
                ] = f"homekit={str(homekit).lower()};alexa={str(alexa).lower()}"
                save(
                    target / "t03-metadata" / f"flags-{int(homekit)}{int(alexa)}.json",
                    json_bytes(source),
                )
        members = project_members(records(kind="metadata", rooms=1))
        meta_name = f"{PROJECT}/project.xml"
        meta = ET.fromstring(members[meta_name])
        meta.find("{*}Project/{*}ProjectInformation").set("Comment", "homekit=true;alexa=true")
        members[meta_name] = ET.tostring(meta, encoding="utf-8", xml_declaration=True)
        save(target / "t03-metadata/flags-11.knxproj", archive_bytes(members))
        invalid = target / "t07-invalid"
        save(invalid / "damaged.knxproj", b"PK\x03\x04broken synthetic archive\n")
        save(invalid / "unsupported.txt", b"Not an ETS project.\n")
        source = json.loads((target / "t01-parser/project-a.json").read_bytes())
        source["locations"] = {}
        save(invalid / "missing-locations.json", json_bytes(source))
        source = json.loads((target / "t01-parser/project-a.json").read_bytes())
        source["group_addresses"] = {}
        save(invalid / "missing-addresses.json", json_bytes(source))
        source = json.loads((target / "t01-parser/project-a.json").read_bytes())
        # Two distinct addresses normalizing to the same generated Item ID.
        original = source["group_addresses"]["1/0/14"]
        duplicate = dict(original, address="1/0/16", name=original["name"] + "!")
        source["group_addresses"]["1/0/16"] = duplicate
        save(invalid / "colliding-names.json", json_bytes(source))
        save(invalid / "malformed.json", b'{"info":\n')
        save(invalid / "protected.knxproj", protected_archive(project_members(records(rooms=1))))
        source = json.loads((target / "t01-parser/project-a.json").read_bytes())
        source["group_addresses"]["1/0/14"].pop("address")
        save(invalid / "missing-ga.json", json_bytes(source))
        source = json.loads((target / "t01-parser/project-a.json").read_bytes())
        source["group_addresses"]["1/0/14"]["address"] = "1/0/256"
        save(invalid / "invalid-ga.json", json_bytes(source))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=HERE)
    arguments = parser.parse_args()
    build(arguments.output, arguments.check)
