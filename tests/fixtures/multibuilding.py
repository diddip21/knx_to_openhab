"""Entirely invented, parser-ready two-building project for Issue #142."""

from xml.etree import ElementTree as ET

from tests.fixtures.openhab_e2e.build_catalog import (
    NS,
    PROJECT,
    archive_bytes,
    element,
    project_members,
    xml_bytes,
)


def project_archive(*, empty_second=False, invalid_reference=False, variant="a"):
    entries = []
    for room in (1, 2):
        for device, function, dpt, status in (
            ("Licht", "Schalten", "1-1", False),
            ("Temperatur", "Ist Temperatur", "9-1", True),
        ):
            index = len(entries) + 1
            entries.append(
                {
                    "id": index,
                    "room": room,
                    "floor": "EG",
                    "device": device,
                    "function": function,
                    "dpt": dpt,
                    "status": status,
                    "name": f"=EG +RM1 {device}:({function})",
                    "description": "",
                    "address": 2048 + index,
                }
            )
    if variant == "b":
        entries[-1]["name"] = "=EG +RM1 TemperaturNeu:(Ist Temperatur)"
    elif variant == "added":
        entries.append(
            {
                **entries[-1],
                "id": 5,
                "address": 2053,
                "name": "=EG +RM1 TemperaturZusatz:(Ist Temperatur)",
            }
        )
    elif variant == "removed":
        entries.pop()
    elif variant == "moved":
        entries[-1]["room"] = 1
    members = project_members(entries, per_room_devices=True)
    path = f"{PROJECT}/0.xml"
    root = ET.fromstring(members[path])
    # Work without the serialization namespace; xml_bytes reattaches it once.
    for node in root.iter():
        node.tag = node.tag.removeprefix("{" + NS + "}")
    locations = root.find("./Project/Installations/Installation/Locations")
    first = locations.find("Space")
    first.set("Name", "Haus A")
    floor = first.find("Space")
    second_room = floor.findall("Space")[1]
    floor.remove(second_room)
    second = element(
        locations,
        "Space",
        Id="B-2",
        Type="Building",
        Name="Haus B",
        Description="Entirely invented second building",
    )
    if not empty_second:
        other_floor = element(second, "Space", Id="F-2", Type="Floor", Name="=EG", Description="EG")
        second_room.set("Name", "+RM1")
        second_room.set("Description", "Test room 1")
        other_floor.append(second_room)
        if invalid_reference:
            second_room.find("DeviceInstanceRef").set("RefId", "D-DOES-NOT-EXIST")
    members[path] = xml_bytes(root)
    return archive_bytes(members)
