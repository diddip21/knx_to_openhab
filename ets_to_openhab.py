"""Module providing a collection of function to generate openhab things/items/sitemap from a knxproject"""

import logging
import os
import re
import shutil
from dataclasses import dataclass, field
from typing import Any

from config import config, datapoint_mappings, normalize_string
from ets_helpers import flags_match, get_co_flags, get_dpt_from_dco
from ets_metadata import description_parts, description_values, has_tag, scene_options
from homekit_config import bridge_count
from openhab_yaml import (
    add_channel,
    add_item,
    new_model,
    normalize_icon,
    parse_assignments,
    parse_item_type,
    parse_metadata,
    parse_tags,
    parse_visibility,
    write_yaml,
)
from utils import get_datapoint_type

logger = logging.getLogger(__name__)

pattern_items_Name: str = config["regexpattern"]["items_Name"]
pattern_items_Label: str = config["regexpattern"]["items_Label"]

# global house,all_addresses,used_addresses
GWIP: str | None = None
B_HOMEKIT = False
B_ALEXA = False
HOMEKIT_MAX_ACCESSORIES_PER_INSTANCE = 130
floors: list[dict[str, Any]] = []
all_addresses: list[dict[str, Any]] = []
export_to_influx: list[dict[str, Any]] = []
used_addresses: list[dict[str, Any]] = []
partial_dimmers: list[dict[str, Any]] = []  # collect incomplete dimmer definitions
partial_unknowns: list[dict[str, Any]] = []  # collect other partials if needed

equipments: dict[str, Any] = {}
FENSTERKONTAKTE: list[str] = []
PRJ_NAME = "Our Home"

HOMEKIT_KEY_EXTENTS = "homekit_rollershutter_sendUpDownForExtents"
HOMEKIT_KEY_STOP = "homekit_rollershutter_stop"
HOMEKIT_KEY_STOP_SAME_DIRECTION = "homekit_rollershutter_stopSameDirection"


def general_bool(value, default):
    """Interpret a general configuration value as a strict boolean.

    ``None`` and unrecognized values fall back to ``default`` so existing
    configurations keep working when a new key is introduced.
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    normalized = str(value).strip().casefold()
    if normalized in ("yes", "true", "t", "1"):
        return True
    if normalized in ("no", "false", "f", "0"):
        return False
    return default


def get_co_by_functiontext(cos, config_functiontexts, checkwriteflag=True):
    """
    Diese Funktion sucht in einer Liste von Kommunikationsobjekten (cos) nach einem bestimmten Funktions-Text.

    Args:
        cos (list): Eine Liste von Kommunikationsobjekten.
        config_functiontexts (list): Eine Liste von Funktions-Texten, die gesucht werden sollen.
        checkwriteflag (bool): Ein optionaler Parameter, der angibt, ob das 'write'-Flag überprüft werden soll. Standardmäßig True.

    Returns:
        dict or None: Das gefundene Kommunikationsobjekt oder None, wenn keines gefunden wurde.
    """
    # Überprüfen, ob Kommunikationsobjekte vorhanden sind
    if "communication_object" in cos:
        for co in cos["communication_object"]:
            # Überprüfen, ob das 'write'-Flag überprüft werden soll und ob es aktiviert ist
            if checkwriteflag:
                if "flags" in co:
                    if "write" in co["flags"]:
                        if not co["flags"]["write"]:
                            continue
            # Überprüfen, ob der Funktions-Text in der Konfiguration vorhanden ist
            if normalize_string(co["function_text"]) in config_functiontexts:
                return co
    return None


def get_address_from_dco_enhanced(co, config_key, define):
    """
    Enhanced search for group addresses with flag and DPT filtering.

    Args:
        co: Base communication object
        config_key: Key in the define config (e.g. 'status_suffix')
        define: Definition from config.json (e.g. config['defines']['dimmer'])

    Returns:
        dict or None: Found group address or None

    Example:
        dimmwert_status = get_address_from_dco_enhanced(
            co,
            'status_suffix',
            config['defines']['dimmer']
        )
    """
    # Extract configuration
    function_texts_key = config_key
    dpts_key = config_key.replace("_suffix", "_dpts")
    flags_key = config_key.replace("_suffix", "_flags")

    # Get config values (with fallback to old method)
    function_texts = define.get(function_texts_key, [])
    expected_dpts = define.get(dpts_key, None)
    expected_flags = define.get(flags_key, None)

    # Channel/Text grouping
    group_channel = co.get("channel")
    group_text = co.get("text")

    if "device_communication_objects" not in co:
        return None

    # Collect candidates
    candidates = []

    # Sort candidates by number (ascending) to behave deterministically
    sorted_dcos = sorted(
        co["device_communication_objects"],
        key=lambda x: int(x.get("number", 999999)),
    )

    for dco in sorted_dcos:
        # Filter 1: Channel/Text match
        if group_channel:
            if group_channel != dco.get("channel"):
                continue
        elif group_text:
            if group_text != dco.get("text"):
                continue

        # Filter 2: DPT filtering (if defined in config)
        if expected_dpts:
            dco_dpst = get_dpt_from_dco(dco)
            if dco_dpst:
                if dco_dpst not in expected_dpts:
                    continue
            else:
                continue

        # Filter 3: Flag filtering (if defined in config)
        if expected_flags:
            dco_flags = get_co_flags(dco)
            if not flags_match(dco_flags, expected_flags):
                continue

        # Filter 4: Function text (only as fallback if neither DPT nor flags are defined)
        # If DPT or flags are defined, we rely on those instead of function_text
        if not expected_dpts and not expected_flags:
            # No DPT/flag filtering - use function_text as primary filter
            if function_texts:
                if normalize_string(dco.get("function_text", "")) not in function_texts:
                    continue

        # Search for group address
        search_address = [
            x for x in all_addresses if x["Address"] in dco.get("group_address_links", [])
        ]

        if search_address:
            candidates.append(
                {
                    "dco": dco,
                    "addresses": search_address,
                    "channel_match": (
                        group_channel == dco.get("channel") if group_channel else False
                    ),
                }
            )

    if not candidates:
        return None

    # Prioritization:
    # 1. Channel match
    # 2. Fewest linked addresses
    candidates.sort(key=lambda x: (not x["channel_match"], len(x["addresses"])))

    best_candidate = candidates[0]
    if len(best_candidate["addresses"]) == 1:
        return best_candidate["addresses"][0]
    else:
        return min(
            best_candidate["addresses"],
            key=lambda sa: len(sa.get("communication_object", [])),
        )


def get_address_from_dco(co, config_functiontexts):
    """
    Diese Funktion sucht in einem Kommunikationsobjekt (co) nach einem Funktions-Text und filtert nach Gruppenzugehörigkeit entweder über die Channels oder über den 'text'.

    Args:
        co (dict): Ein einzelnes Kommunikationsobjekt.
        config_functiontexts (list): Eine Liste von Funktions-Texten, die gesucht werden sollen.

    Returns:
        dict or None: Das gefundene Kommunikationsobjekt oder None, wenn keines gefunden wurde.
    """
    group_channel = None
    group_text = None
    # Verwende "channel" für die Gruppierung oder alternativ "text"
    if "channel" in co:
        group_channel = co["channel"]
    if "text" in co:
        group_text = co["text"]
    # Überprüfen, ob "device_communication_objects" im Kommunikationsobjekt vorhanden ist
    if "device_communication_objects" in co:
        for y in co["device_communication_objects"]:
            # Überprüfen, ob der Kanal übereinstimmt (falls vorhanden)
            if group_channel:
                if group_channel != y["channel"]:
                    continue
            else:
                # Überprüfen, ob der Text übereinstimmt (falls vorhanden)
                if group_text:
                    if group_text != y["text"]:
                        continue
            # Überprüfen, ob der Funktions-Text in der Konfiguration vorhanden ist
            if normalize_string(y["function_text"]) in config_functiontexts:
                # Suche nach der Adresse, die mit den Gruppenadressen verknüpft ist
                search_address = [
                    x for x in all_addresses if x["Address"] in y["group_address_links"]
                ]
                # Wenn genau eine Adresse gefunden wurde, gib sie zurück
                if len(search_address) == 1:
                    return search_address[0]
                # Wenn mehrere Adressen gefunden wurden, wähle die mit den wenigsten Kommunikationsobjekten
                elif len(search_address) > 1:
                    lowlenco = 99
                    lowco = None
                    for sa in search_address:
                        if "communication_object" in sa:
                            if len(sa["communication_object"]) < lowlenco:
                                lowlenco = len(sa["communication_object"])
                                lowco = sa
                    return lowco
    return None


def process_description(descriptions, variable):
    """
    Process description parts and update corresponding variables.
    """
    for key, value in description_values(descriptions).items():
        if key == "debug":
            variable["visibility"] = "visibility=[extended_view==ON]"
        elif key == "icon":
            variable["icon"] = "<" + value + ">"
        elif key == "semantic":
            variable["semantic"] = '["' + value.replace(",", '","') + '"] '
        elif key == "synonyms":
            variable["synonyms"] = "{ " + 'synonyms="' + value + '" } '
        elif key == "name":
            variable["name"] = value
    return variable


def generate_floor_configuration(floor, floor_nr):
    """
    Generate configuration entries for a floor.
    """
    floor_configuration = ""
    floor_name = floor["Group name"]
    if config["general"]["FloorNameFromDescription"] and floor["Description"] != "":
        floor_name = floor["Description"]
    description = description_parts(floor["Description"])
    floor_variables = {
        "visibility": "",
        "semantic": '["Location"]',
        "synonyms": "",
        "icon": "",
        "name": floor_name,
    }
    floor_variables = process_description(description, floor_variables)

    floor_configuration += f"Group   map{floor_nr}   \"{floor_variables['name']}\" {floor_variables['icon']} (Base) {floor_variables['semantic']} {floor_variables['synonyms']}\n"
    # floor_configuration += f"Group:Rollershutter:AVG        map{floor_nr}_Blinds         \"{floor_variables['name']} Jalousie/Rollo\"                      <rollershutter>    (map{floor_nr})                  [\"Blinds\"]         {{stateDescription=\"\"[pattern=\"%.1f %unit%\"]}} \n"
    # floor_configuration += f"Group:Switch:OR(ON, OFF)       map{floor_nr}_Lights         \"{floor_variables['name']} Beleuchtung\"                         <light>            (map{floor_nr})                  [\"Light\"] \n"
    # floor_configuration += f"Group:Switch:OR(ON, OFF)       map{floor_nr}_Presence       \"{floor_variables['name']} Präsenz [MAP(presence.map):%s]\"      <presence>         (map{floor_nr},Base)                  [\"Presence\"] \n"
    # floor_configuration += f"Group:Contact:OR(OPEN, CLOSED) map{floor_nr}_Contacts       \"{floor_variables['name']} Öffnungsmelder\"                      <contact>          (map{floor_nr})                [\"OpenState\"] \n"
    # floor_configuration += f"Group:Number:Temperature:AVG   map{floor_nr}_Temperature    \"{floor_variables['name']} Ø Temperatur\"                        <temperature>      (map{floor_nr})             [\"Measurement\", \"Temperature\"]        {{stateDescription=\"\"[pattern=\"%.1f %unit%\"]}} \n"
    return floor_configuration, floor_variables["name"], floor_variables


def generate_room_configuration(room, floor_nr, room_nr):
    """
    Generate configuration entries for a room.
    """
    room_configuration = ""
    room_name = room["Group name"]
    if config["general"]["RoomNameFromDescription"] and room["Description"] != "":
        room_name = room["Description"]
    # room_name_original = room_name
    description = description_parts(room["Description"])
    room_variables = {
        "visibility": "",
        "semantic": f'["Room", "{room_name}"]' if room_name else '["Room"]',
        "icon": "",
        "synonyms": "",
        "name": room_name,
    }
    room_variables = process_description(description, room_variables)

    room_configuration += f"Group   map{floor_nr}_{room_nr}   \"{room_variables['name']}\"  {room_variables['icon']}  (map{floor_nr})   {room_variables['semantic']} {room_variables['synonyms']}\n"
    return room_configuration, room_variables["name"], room_variables


@dataclass
class _GenerationOutput:
    """Per-call output and accessory counter; legacy address/export globals remain shared."""

    items: str = ""
    sitemap: str = ""
    things: str = ""
    yaml_model: dict[str, Any] = field(
        default_factory=lambda: new_model(PRJ_NAME, GWIP, config.get("sitemap_label", "MiCasa"))
    )
    homekit_bridges: int = field(default_factory=lambda: bridge_count(config.get("general", {})))
    homekit_accessories: int = 0

    def next_homekit_instance(self):
        """Allocate once per accessory root, never per group characteristic."""
        self.homekit_accessories += 1
        if self.homekit_bridges == 1:
            if self.homekit_accessories == HOMEKIT_MAX_ACCESSORIES_PER_INSTANCE + 1:
                logger.warning(
                    "HomeKit: more than %s accessories remain on bridge 1; check bridge capacity "
                    "and configure homekit_bridge_count only for existing bridges",
                    HOMEKIT_MAX_ACCESSORIES_PER_INSTANCE,
                )
            return 1
        instance = (self.homekit_accessories - 1) // HOMEKIT_MAX_ACCESSORIES_PER_INSTANCE + 1
        if instance > self.homekit_bridges:
            raise ValueError(
                f"HomeKit bridge capacity exceeded ({self.homekit_bridges} bridges × "
                f"{HOMEKIT_MAX_ACCESSORIES_PER_INSTANCE} accessories); configure additional "
                "existing bridges or reduce HomeKit accessories"
            )
        return instance


@dataclass
class _RoomOutput:
    name: str
    widget: dict[str, Any]
    group: str = ""


@dataclass
class _AddressGeneration:
    """Values passed from recognition through metadata preparation to emission."""

    output: _GenerationOutput
    room_output: _RoomOutput
    address: dict[str, Any]
    floor: dict[str, Any]
    room: dict[str, Any]
    floor_nr: int
    room_nr: int
    used: bool = False
    auto_add: bool = False
    item_icon: Any = None
    co: Any = None
    sitemap_type: str = "Default"
    metadata: str = ""
    meta_homekit: str = ""
    meta_alexa: str = ""
    semantic_info: str = ""
    lovely_name: str = ""
    item_label: str = ""
    item_type: str = ""
    thing_address_info: str = ""
    description: Any = None
    equipment: str = ""
    equip_homekit: str = ""
    equip_alexa: str = ""
    homekit_equipment_options: list[str] = field(default_factory=list)
    grp_metadata: str = ""
    floor_grp: Any = None
    define: Any = None
    item_name: str = ""
    item_variables: dict[str, Any] = field(default_factory=dict)
    synonyms: str = ""
    channel_uid: str = ""


def gen_building(include_yaml_model=False):
    """Generate floors/rooms in order, preserving the three passes and legacy globals."""
    state = _GenerationOutput()
    for floor_nr, floor in enumerate(floors, 1):
        _generate_floor(state, floor, floor_nr)
    if include_yaml_model:
        return state.items, state.sitemap, state.things, state.yaml_model
    return state.items, state.sitemap, state.things


def _generate_floor(state, floor, floor_nr):
    """Emit one floor and its rooms without changing traversal order."""
    floor_configuration, floor_name, floor_variables = generate_floor_configuration(floor, floor_nr)
    state.items += floor_configuration
    state.sitemap += f'Frame label="{floor_name}" {{\n'
    floor_item: dict[str, Any] = {
        "type": "Group",
        "label": floor_variables["name"],
        "icon": normalize_icon(floor_variables["icon"]),
        "groups": ["Base"],
        "tags": parse_tags(floor_variables["semantic"]),
        "metadata": parse_metadata(floor_variables["synonyms"]),
    }
    add_item(state.yaml_model, f"map{floor_nr}", floor_item)
    yaml_floor_widget: dict[str, Any] = {
        "type": "Frame",
        "label": floor_name,
        "widgets": [],
    }
    state.yaml_model["sitemaps"]["knx"]["widgets"].append(yaml_floor_widget)
    for room_nr, room in enumerate(floor["rooms"], 1):
        _generate_room(state, floor, floor_nr, room, room_nr, yaml_floor_widget)
    state.sitemap += "}\n"


def _generate_room(state, floor, floor_nr, room, room_nr, yaml_floor_widget):
    """Build one room; finish each address before advancing the shared consumption queue."""
    room_configuration, room_name, room_variables = generate_room_configuration(
        room, floor_nr, room_nr
    )
    state.items += room_configuration
    state.sitemap += f"     Group item=map{floor_nr}_{room_nr} {room_variables['visibility']} label=\"{room_name}\" "
    room_item: dict[str, Any] = {
        "type": "Group",
        "label": room_variables["name"],
        "icon": normalize_icon(room_variables["icon"]),
        "groups": [f"map{floor_nr}"],
        "tags": parse_tags(room_variables["semantic"]),
        "metadata": parse_metadata(room_variables["synonyms"]),
    }
    room_item_name = f"map{floor_nr}_{room_nr}"
    add_item(state.yaml_model, room_item_name, room_item)
    yaml_room_widget: dict[str, Any] = {
        "type": "Group",
        "item": room_item_name,
        "label": room_name,
    }
    if visibility := parse_visibility(room_variables["visibility"]):
        yaml_room_widget["visibility"] = visibility
    yaml_floor_widget["widgets"].append(yaml_room_widget)

    addresses = room["Addresses"]
    logger.debug("Room: %s and %s Adresses", room_name, len(addresses))
    room_output = _RoomOutput(room_name, yaml_room_widget)
    # Pass 0: composites; pass 1: remaining switches; pass 2: switches then DPTs.
    for run in range(3):
        for i in range(len(addresses)):
            _generate_address(
                state, room_output, floor, room, floor_nr, room_nr, room["Addresses"][i], run
            )
    if room_output.group != "":
        state.sitemap += f" {{\n{room_output.group}\n    }}\n"
    else:
        state.sitemap += "\n"


def _generate_address(state, room_output, floor, room, floor_nr, room_nr, address, run):
    """Recognize, decorate, emit, then consume one address in its original pass."""
    if not any(item["Address"] == address["Address"] for item in all_addresses):
        return
    if address["Address"] == "3/1/11":
        logger.debug("Adress found - Breakpoint?")
    entry = _AddressGeneration(state, room_output, address, floor, room, floor_nr, room_nr)
    # lovely_name = ' '.join(address['Group name'].replace(house[floor_nr]['rooms'][room_nr]['Group name'],'').replace(house[floor_nr]['Group name'],'').split())
    entry.lovely_name = entry.address["Group name"]
    entry.item_label = entry.lovely_name
    entry.description = description_parts(entry.address["Description"])

    # print(f"--- processing: {lovely_name}")
    # print(address)

    if "ignore" in entry.description:
        return

    shortened_name = " ".join(
        entry.address["Group name"]
        .replace(entry.room["Group name"], "")
        .replace(entry.room["name_short"], "")
        .replace(entry.floor["Group name"], "")
        .replace(entry.floor["name_short"], "")
        .split()
    )
    entry.item_name = f"i_{entry.floor['name_short']}_{entry.room['name_short']}_{shortened_name}"
    entry.item_name = entry.item_name.translate(config["special_char_map"])
    entry.item_name = re.sub(pattern_items_Name, "", entry.item_name)
    if run == 0 and not _recognize_composite(entry):
        return
    if run > 0 and not _recognize_switch(entry):
        return
    if run > 1:
        _map_single_datapoint(entry)
    _apply_device_metadata(entry)
    if entry.used:
        used_addresses.append(address["Address"])
    if entry.auto_add:
        _emit_address(entry)
    _consume_used_addresses()


def _recognize_dimmer(entry):
    """Recognize this composite and preserve its consumption/report side effects."""
    entry.define = config["defines"]["dimmer"]
    # bol = [x for x in define['absolut_suffix'] if x in address['Group name']]
    entry.co = get_co_by_functiontext(entry.address, entry.define["absolut_suffix"])
    if not entry.co:
        return False

    basename = entry.address["Group name"]
    dimmwert_status = get_address_from_dco_enhanced(entry.co, "status_suffix", entry.define)
    for drop_name in entry.define["drop"]:
        drop_addr = data_of_name(
            all_addresses,
            basename,
            drop_name,
            entry.define["absolut_suffix"],
        )
        if drop_addr:
            used_addresses.append(drop_addr["Address"])
    relative_option = ""
    switch_option = ""
    switch_option_status = ""
    if dimmwert_status:
        entry.used = True
        used_addresses.append(dimmwert_status["Address"])
        relative_command = get_address_from_dco_enhanced(entry.co, "relativ_suffix", entry.define)
        if relative_command:
            used_addresses.append(relative_command["Address"])
            relative_option = f", increaseDecrease=\"{relative_command['Address']}\""
        switch_command = get_address_from_dco_enhanced(entry.co, "switch_suffix", entry.define)
        if switch_command:
            used_addresses.append(switch_command["Address"])
            switch_status_command = get_address_from_dco_enhanced(
                entry.co, "switch_status_suffix", entry.define
            )
            if switch_status_command:
                used_addresses.append(switch_status_command["Address"])
                switch_option_status = f"+<{switch_status_command['Address']}"
            switch_option = f", switch=\"{switch_command['Address']}{switch_option_status}\""

        entry.auto_add = True
        entry.item_type = "Dimmer"
        entry.thing_address_info = f"position=\"{entry.address['Address']}+<{dimmwert_status['Address']}\"{switch_option}{relative_option}"
        entry.equipment = "Lightbulb"
        entry.semantic_info = '["Light"]'
        entry.item_icon = "light"
        if B_HOMEKIT:
            entry.meta_homekit = ', homekit="Lighting, Lighting.Brightness"'
        if B_ALEXA:
            entry.meta_alexa = ', alexa = "Light"'
    else:
        logger.warning(
            "incomplete dimmer: %s / %s",
            basename,
            entry.address["Address"],
        )
        partial_dimmers.append(
            {
                "name": basename,
                "address": entry.address["Address"],
                "dpt": entry.address.get("DatapointType"),
            }
        )
    return True


def _recognize_shutter(entry):
    """Recognize this composite and preserve its consumption/report side effects."""
    entry.define = config["defines"]["rollershutter"]
    entry.co = get_co_by_functiontext(entry.address, entry.define["up_down_suffix"])
    if not entry.co:
        return False

    basename = entry.address["Group name"]
    fahren_auf_ab = entry.address
    for drop_name in entry.define["drop"]:
        drop_addr = data_of_name(
            all_addresses,
            basename,
            drop_name,
            entry.define["up_down_suffix"],
        )
        if drop_addr:
            used_addresses.append(drop_addr["Address"])
    option_stop = ""
    option_position = ""
    option_position_absolute = ""
    option_position_status = ""
    if fahren_auf_ab:
        used_addresses.append(fahren_auf_ab["Address"])
        fahren_stop = get_address_from_dco_enhanced(entry.co, "stop_suffix", entry.define)
        if fahren_stop:
            used_addresses.append(fahren_stop["Address"])
            option_stop = f", stopMove=\"{fahren_stop['Address']}\""
        absolute_position = get_address_from_dco_enhanced(
            entry.co, "absolute_position_suffix", entry.define
        )
        absolute_position_status = get_address_from_dco_enhanced(
            entry.co, "status_suffix", entry.define
        )
        if absolute_position or absolute_position_status:
            if absolute_position:
                used_addresses.append(absolute_position["Address"])
                option_position_absolute = f"{absolute_position['Address']}"
            if absolute_position_status:
                used_addresses.append(absolute_position_status["Address"])
                if absolute_position:
                    option_position_status = f"+<{absolute_position_status['Address']}"
                else:
                    option_position_status = f"<{absolute_position_status['Address']}"
            option_position = f', position="{option_position_absolute}{option_position_status}"'

        entry.auto_add = True
        entry.item_type = "Rollershutter"
        entry.thing_address_info = (
            f"upDown=\"{fahren_auf_ab['Address']}\"{option_stop}{option_position}"
        )
        entry.equipment = "Blinds"
        entry.semantic_info = '["Blinds"]'
        entry.item_icon = "rollershutter"
        if B_HOMEKIT:
            entry.equip_homekit = 'homekit = "WindowCovering"'
            entry.meta_homekit = ', homekit = "CurrentPosition, TargetPosition, PositionState"'
            homekit_general = config.get("general", {})
            entry.homekit_equipment_options = []
            if general_bool(homekit_general.get(HOMEKIT_KEY_EXTENTS), True):
                entry.homekit_equipment_options.append("sendUpDownForExtents=true")
            if general_bool(homekit_general.get(HOMEKIT_KEY_STOP), False):
                entry.homekit_equipment_options.append("stop=true")
            if general_bool(
                homekit_general.get(HOMEKIT_KEY_STOP_SAME_DIRECTION),
                False,
            ):
                entry.homekit_equipment_options.append("stopSameDirection=true")
        if B_ALEXA:
            entry.equip_alexa = 'alexa = "Blind"'
            entry.meta_alexa = ', alexa = "PositionState"'
    else:
        logger.error("incomplete rollershutter: %s", basename)
    return True


def _recognize_heating(entry):
    """Recognize this composite and preserve its consumption/report side effects."""
    entry.define = config["defines"]["heating"]
    entry.co = get_co_by_functiontext(entry.address, entry.define["level_suffix"])
    if not entry.co:
        return False
    basename = entry.address["Group name"]
    betriebsmodus = entry.address
    option_status_betriebsmodus = ""
    if betriebsmodus:
        used_addresses.append(betriebsmodus["Address"])
        betriebsmodus_status = get_address_from_dco_enhanced(
            entry.co, "status_level_suffix", entry.define
        )
        if betriebsmodus_status:
            used_addresses.append(betriebsmodus_status["Address"])
            option_status_betriebsmodus = f"+<{betriebsmodus_status['Address']}"
        entry.auto_add = True
        entry.item_type = "Number:Dimensionless"
        ga = "5.010"
        if entry.address["DatapointType"] == "DPST-20-102":
            entry.item_type = "Number"
            ga = "20.102"
        entry.thing_address_info = (
            f"ga=\"{ga}:{entry.address['Address']}{option_status_betriebsmodus}\""
        )
        entry.item_label = f"{entry.lovely_name}"
        entry.equipment = "HVAC"
        if B_HOMEKIT:
            entry.equip_homekit = 'homekit = "Thermostat"'
            entry.meta_homekit = ', homekit = "CurrentHeatingCoolingMode, TargetHeatingCoolingMode" [OFF="4", HEAT="1", COOL="2"]'
        if B_ALEXA:
            entry.equip_alexa = 'alexa = "Thermostat"'
            entry.meta_alexa = ', alexa = "HeatingCoolingMode" [OFF="4", HEAT="1", COOL="2"]'
        entry.semantic_info = '["HVAC"]'
        entry.item_icon = "heating_mode"
        entry.metadata = ', stateDescription=""[options="NULL=unbekannt ...,1=Komfort,2=Standby,3=Nacht,4=Frostschutz"], commandDescription=""[options="1=Komfort,2=Standby,3=Nacht,4=Frostschutz"], listWidget=""[iconUseState="true"]'

    else:
        logger.error("incomplete heating: %s", basename)
    return True


def _recognize_composite(entry):
    """Pass 0 only: preserve dimmer/shutter/heating precedence."""
    if entry.address["DatapointType"] == get_datapoint_type("dimmer"):
        return _recognize_dimmer(entry)
    elif entry.address["DatapointType"] == get_datapoint_type("rollershutter"):
        return _recognize_shutter(entry)
    elif entry.address["DatapointType"] in (
        get_datapoint_type("heating"),
        get_datapoint_type("heating_mode"),
    ):
        return _recognize_heating(entry)
    return True


def _recognize_switch(entry):
    """Passes 1 and 2: recognize a remaining switch and its feedback."""
    if entry.address["DatapointType"] == get_datapoint_type("switch"):
        entry.define = config["defines"]["switch"]
        entry.item_type = "Switch"
        entry.item_label = entry.lovely_name
        entry.co = get_co_by_functiontext(entry.address, entry.define["switch_suffix"])
        if not entry.co:
            return False

        status = get_address_from_dco_enhanced(entry.co, "status_suffix", entry.define)
        if status:
            entry.auto_add = True
            used_addresses.append(status["Address"])
            entry.thing_address_info = f"ga=\"{entry.address['Address']}+<{status['Address']}\""
        else:
            entry.auto_add = True
            entry.thing_address_info = f"ga=\"{entry.address['Address']}\""
        entry.semantic_info = '["Switch"]'
        entry.item_icon = "switch"
        if B_HOMEKIT:
            entry.meta_homekit = ', homekit="Switchable"'
        if B_ALEXA:
            entry.meta_alexa = ', alexa = "Switch"'
    return True


def _map_single_datapoint(entry):
    """Pass 2 only: map DPTs, window contacts and scenes after pairing."""
    for datapoint_type, mapping_info in datapoint_mappings.items():
        if entry.address["DatapointType"] == datapoint_type:
            entry.auto_add = True
            entry.item_type = mapping_info["item_type"]
            if entry.item_type.casefold() in config["defines"]:
                entry.define = config["defines"][entry.item_type.casefold()]
            entry.thing_address_info = (
                f"ga=\"{mapping_info['ga_prefix']}:{entry.address['Address']}\""
            )
            if "=" in mapping_info["ga_prefix"]:
                split_info = mapping_info["ga_prefix"].split("=")
                entry.thing_address_info = (
                    f"{split_info[0]}=\"{split_info[1]}:{entry.address['Address']}\""
                )
            entry.item_label = f"{entry.lovely_name}"
            entry.metadata = f"{mapping_info['metadata']}"
            if B_HOMEKIT:
                entry.meta_homekit = f"{mapping_info['homekit']}"
            if B_ALEXA:
                entry.meta_alexa = f"{mapping_info['alexa']}"
            entry.semantic_info = f"{mapping_info['semantic_info']}"
            entry.item_icon = mapping_info["item_icon"]
            if "Soll" in entry.lovely_name:
                entry.semantic_info = entry.semantic_info.replace("Measurement", "Setpoint")
                entry.meta_homekit = entry.meta_homekit.replace(
                    "CurrentTemperature", "TargetTemperature"
                )
            break
    # window/door
    if entry.address["DatapointType"] == get_datapoint_type("window_contact"):
        entry.equipment = "Window"
        FENSTERKONTAKTE.append({"item_name": entry.item_name, "name": entry.address["Group name"]})

    # Szene
    if entry.address["DatapointType"] == get_datapoint_type("scene"):
        entry.used = True
        ga = "17.001"
        if entry.address["DatapointType"] == "DPST-18-1":
            ga = "18.001"

        data_str = scene_options(entry.description)
        if data_str:
            entry.metadata = f', stateDescription=""[options="NULL=unbekannt ...,{data_str}"], commandDescription=""[options="{data_str}"]'
            entry.item_label = entry.lovely_name

            entry.auto_add = True
            entry.item_type = "Number"
            entry.thing_address_info = f"ga=\"{ga}:{entry.address['Address']}\""
            entry.semantic_info = '["Equipment"]'
            entry.item_icon = "movecontrol"
            entry.sitemap_type = "Selection"
        else:
            logger.warning(
                "no mapping for scene %s %s",
                entry.address["Address"],
                entry.address["Group name"],
            )


def _apply_device_metadata(entry):
    """Apply configured device overrides before description tags."""
    if entry.define and "change_metadata" in entry.define:
        for item in entry.define["change_metadata"]:
            if item in entry.address["Group name"]:
                for var in entry.define["change_metadata"][item]:
                    match var:
                        case "semantic_info":
                            entry.semantic_info = entry.define["change_metadata"][item][var]
                        case "item_icon":
                            entry.item_icon = entry.define["change_metadata"][item][var]
                        case "equipment":
                            entry.equipment = entry.define["change_metadata"][item][var]
                        case "homekit":
                            if B_HOMEKIT:
                                entry.meta_homekit = entry.define["change_metadata"][item][var]
                        case "alexa":
                            if B_ALEXA:
                                entry.meta_alexa = entry.define["change_metadata"][item][var]


def _prepare_item_presentation(entry):
    """Apply description tags and the existing label/icon normalization in order."""
    used_addresses.append(entry.address["Address"])
    entry.item_variables = {
        "visibility": "",
        "semantic": entry.semantic_info,
        "synonyms": "",
        "icon": entry.item_icon,
        "name": entry.item_label,
    }
    entry.item_variables = process_description(entry.description, entry.item_variables)
    entry.semantic_info = entry.item_variables["semantic"]
    entry.item_icon = entry.item_variables["icon"]
    entry.synonyms = entry.item_variables["synonyms"]
    entry.item_label = entry.item_variables["name"]
    # remove generic description if unneccessary
    item_label_short = entry.item_label
    for drop in config["defines"]["drop_words"]:
        item_label_short = item_label_short.replace(drop, "")
    # remvoe floor and room from label
    if entry.floor["name_short"]:
        item_label_short = item_label_short.replace(entry.floor["name_short"], "")
    # remove text by item_label pattern
    item_label_short = re.sub(pattern_items_Label, "", item_label_short)
    item_label_short = item_label_short.replace("|", " ")
    item_label_short = item_label_short.replace("  ", " ")
    if item_label_short != "":
        entry.item_label = item_label_short

    if not entry.item_icon:
        entry.item_icon = ""
    elif not entry.item_icon.startswith("<"):
        entry.item_icon = f"<{entry.item_icon}>"

    entry.item_label = entry.item_label.replace(entry.room["Group name"], entry.room_output.name)
    entry.item_label = re.sub(r"\[.*\]", "", entry.item_label)
    entry.item_label = re.sub(r"\|.*\:", "", entry.item_label)
    entry.item_label = re.sub(
        r"^\W+|\W+$", "", entry.item_label
    )  # removes special cahrs on start/end
    entry.item_label = entry.item_label.strip()


def _emit_channel(entry):
    """Append the legacy channel and structured channel together."""
    thing_type = entry.item_type.lower().split(":")[0]
    entry.output.things += f"Type {thing_type}    :   {entry.item_name}   \"{entry.address['Group name']}\"   [ {entry.thing_address_info} ]\n"
    entry.channel_uid = add_channel(
        entry.output.yaml_model,
        entry.item_name,
        thing_type,
        entry.address["Group name"],
        parse_assignments(entry.thing_address_info),
    )


def _emit_equipment(entry):
    """Create or reuse equipment using the existing label-based grouping."""
    root = f"map{entry.floor_nr}_{entry.room_nr}"

    # Central function override for OpenHAB group
    # keyword = config.get("general", {}).get("central_function_keyword", "zentral")
    # if address["Group name"].casefold().startswith(keyword.casefold()):
    #    root = config.get("general", {}).get("central_function_group", "Base")

    if entry.equipment != "":
        if entry.item_label not in equipments:
            equipments[entry.item_label] = entry.item_name
            if entry.equip_homekit:
                group_options = [f"instance={entry.output.next_homekit_instance()}"]
                group_options.extend(entry.homekit_equipment_options)
                entry.equip_homekit += f" [{', '.join(group_options)}]"
                entry.grp_metadata += entry.equip_homekit
            if entry.equip_alexa:
                if entry.grp_metadata:
                    entry.grp_metadata += ", "
                entry.grp_metadata += entry.equip_alexa
            if entry.grp_metadata:
                entry.grp_metadata = f"{{ {entry.grp_metadata} }}"
            entry.output.items += f'Group   equipment_{entry.item_name}   "{entry.item_label}"  {entry.item_icon}  ({root})   ["{entry.equipment}"] {entry.grp_metadata}\n'
            add_item(
                entry.output.yaml_model,
                f"equipment_{entry.item_name}",
                {
                    "type": "Group",
                    "label": entry.item_label,
                    "icon": normalize_icon(entry.item_icon),
                    "groups": [root],
                    "tags": [entry.equipment],
                    "metadata": parse_metadata(entry.grp_metadata),
                },
            )
            root = f"equipment_{entry.item_name}"
        else:
            root = f"equipment_{equipments[entry.item_label]}"
    if entry.item_label in equipments:
        root = f"equipment_{equipments[entry.item_label]}"
    return root


def _apply_integrations(entry, root):
    """Allocate HomeKit roots and append enabled integration metadata."""
    if B_HOMEKIT and entry.meta_homekit:
        # The add-on selects the bridge on the root group only.
        root_homekit = entry.output.yaml_model["items"][root].get("metadata", {}).get("homekit")
        if not root_homekit:
            instance = entry.output.next_homekit_instance()
            if "]" in entry.meta_homekit:
                entry.meta_homekit = entry.meta_homekit.replace("]", f" ,instance={instance}]")
            else:
                entry.meta_homekit += f" [instance={instance}]"
        entry.metadata += entry.meta_homekit
    if B_ALEXA and entry.meta_alexa:
        entry.metadata += entry.meta_alexa
    if entry.floor_grp:
        root = f"{root},{entry.floor_grp}"
    return root


def _emit_item_and_widget(entry, root):
    """Append equivalent legacy/model items and their room widgets."""
    item_synonyms = (
        ", " + entry.synonyms.strip().removeprefix("{").removesuffix("}").strip()
        if entry.synonyms
        else ""
    )
    entry.output.items += f'{entry.item_type}   {entry.item_name}   "{entry.item_label}"   {entry.item_icon}   ({root})   {entry.semantic_info}    {{ channel="knx:device:bridge:generic:{entry.item_name}" {entry.metadata}{item_synonyms} }}\n'
    entry.room_output.group += f"        {entry.sitemap_type} item={entry.item_name} label=\"{entry.item_label}\" {entry.item_variables['visibility']}\n"
    yaml_item = parse_item_type(entry.item_type)
    yaml_item.update(
        {
            "label": entry.item_label,
            "icon": normalize_icon(entry.item_icon),
            "groups": [entry.strip() for entry in root.split(",")],
            "tags": parse_tags(entry.semantic_info),
            "channel": entry.channel_uid,
            "metadata": parse_metadata(entry.metadata, entry.synonyms),
        }
    )
    add_item(entry.output.yaml_model, entry.item_name, yaml_item)
    yaml_widget: dict[str, Any] = {
        "type": entry.sitemap_type,
        "item": entry.item_name,
        "label": entry.item_label,
    }
    if visibility := parse_visibility(entry.item_variables["visibility"]):
        yaml_widget["visibility"] = visibility
    entry.room_output.widget.setdefault("widgets", []).append(yaml_widget)


def _emit_address(entry):
    """Emit an accepted address, then record its persistence selection."""
    _prepare_item_presentation(entry)
    _emit_channel(entry)
    root = _emit_equipment(entry)
    root = _apply_integrations(entry, root)
    _emit_item_and_widget(entry, root)
    if has_tag(entry.address["Description"], "influx"):
        if entry.item_name not in export_to_influx:
            export_to_influx.append(entry.item_name)


def _consume_used_addresses():
    """Drain the legacy LIFO consumption queue before the next address."""
    while used_addresses:
        a = used_addresses.pop()
        found_item = next(
            (item for item in all_addresses if item["Address"] == a),
            None,
        )
        if found_item:
            all_addresses.remove(found_item)


def data_of_name(data, name, suffix, replace=""):
    """Function get data from a Name"""
    if isinstance(suffix, str):
        suffix = [
            suffix,
        ]
    if isinstance(replace, str):
        replace = [
            replace,
        ]
    for x in data:
        if x["Group name"] == name:
            continue
        for s in suffix:
            if x["Group name"] == name + s:
                return x
            if x["Group name"] == name + " " + s:
                return x
            for r in replace:
                if x["Group name"] == name.replace(r, s):
                    return x
    return None


def check_unused_addresses():
    """Logs all unused addresses for further manual actions"""
    # process all addresses which were not used
    for address in all_addresses:
        logger.debug(
            "unused: %s: %s with type %s",
            address["Address"],
            address["Group name"],
            address["DatapointType"],
        )


def set_permissions(file_path, configuration=None):
    """
    Sets ownership of the file to the configured user:group.
    """
    cfg = configuration if configuration is not None else config

    target_user = cfg.get("target_user")
    target_group = cfg.get("target_group")

    if not target_user and not target_group:
        return

    try:
        shutil.chown(file_path, user=target_user, group=target_group)
        logger.info("Set permissions for %s to %s:%s", file_path, target_user, target_group)
    except Exception as e:
        logger.warning("Failed to set permissions for %s: %s", file_path, e)


def write_partial_report(cfg):
    """Write report for partial/incomplete detections."""
    if not partial_dimmers and not partial_unknowns:
        return
    import json
    from pathlib import Path

    report = {
        "partial_dimmers": partial_dimmers,
        "partial_other": partial_unknowns,
    }
    try:
        out_path = cfg.get("openhab_path", "openhab")
        Path(out_path).mkdir(parents=True, exist_ok=True)
        Path(out_path, "partial_report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        logger.info("Wrote partial_report.json with %d dimmers", len(partial_dimmers))
    except Exception as e:
        logger.warning("Failed to write partial_report.json: %s", e)


def _export_legacy_model(items, sitemap, things, cfg):
    """Write the pre-5.2 textual Things, Items and Sitemap files."""
    try:
        things_template = open("things.template", "r", encoding="utf8").read()
        if GWIP:
            things_template = things_template.replace("###gwip###", GWIP)
        else:
            logger.info("No Gateway IP found. Using KNX Router mode (multicast).")
            things_template = things_template.replace('type="TUNNEL"', 'type="ROUTER"')
            things_template = re.sub(r'.*ipAddress="###gwip###",.*\n', "", things_template)
            things_template = re.sub(r".*portNumber=3671,.*\n", "", things_template)
            things_template = things_template.replace(
                "autoReconnectPeriod=30", "autoReconnectPeriod=60"
            )

        things = things_template.replace("###things###", things)
        os.makedirs(os.path.dirname(cfg["things_path"]), exist_ok=True)
        with open(cfg["things_path"], "w", encoding="utf8") as f:
            f.write(things)
        logger.info(
            f"Successfully wrote things file to {cfg['things_path']} with {things.count(chr(10)) + 1} lines"
        )
    except Exception as e:
        logger.error(f"Failed to write things file to {cfg['things_path']}: {e}")
        raise
    # export items:
    try:
        items_template = open("items.template", "r", encoding="utf8").read()
        items = items_template.replace("###items###", items)
        items = items.replace("###NAME###", PRJ_NAME)
        os.makedirs(os.path.dirname(cfg["items_path"]), exist_ok=True)
        with open(cfg["items_path"], "w", encoding="utf8") as f:
            f.write(items)
        logger.info(
            f"Successfully wrote items file to {cfg['items_path']} with {items.count(chr(10)) + 1} lines"
        )
    except Exception as e:
        logger.error(f"Failed to write items file to {cfg['items_path']}: {e}")
        raise
    # export sitemap:
    try:
        sitemap_template = open("sitemap.template", "r", encoding="utf8").read()
        sitemap = sitemap_template.replace("###sitemap###", sitemap)
        os.makedirs(os.path.dirname(cfg["sitemaps_path"]), exist_ok=True)
        with open(cfg["sitemaps_path"], "w", encoding="utf8") as f:
            f.write(sitemap)
        logger.info(
            f"Successfully wrote sitemap file to {cfg['sitemaps_path']} with {sitemap.count(chr(10)) + 1} lines"
        )
    except Exception as e:
        logger.error(f"Failed to write sitemap file to {cfg['sitemaps_path']}: {e}")
        raise


def _retire_existing_model_files(paths, active_paths=()):
    """Empty existing inactive model files without creating missing targets."""
    active_paths = {os.path.normcase(os.path.abspath(path)) for path in active_paths if path}
    for path in paths:
        if not path or not os.path.lexists(path):
            continue
        if os.path.normcase(os.path.abspath(path)) in active_paths:
            continue
        if os.path.islink(path) or not os.path.isfile(path):
            raise ValueError(f"Refusing to retire a non-regular model output: {path}")
        if os.stat(path).st_nlink > 1:
            raise ValueError(f"Refusing to retire a model output with multiple hard links: {path}")
        with open(path, "w", encoding="utf8"):
            pass


def export_output(
    items,
    sitemap,
    things,
    configuration=None,
    yaml_model=None,
    include_private_persistence=True,
):
    """Export model and persistence/rules files, optionally excluding the local override."""
    cfg = configuration if configuration is not None else config
    output_format = str(cfg.get("output_format", "legacy")).casefold()
    if output_format not in {"legacy", "yaml"}:
        raise ValueError('output_format must be either "legacy" or "yaml"')

    write_partial_report(cfg)

    if output_format == "yaml":
        if yaml_model is None:
            raise ValueError("yaml_model is required when output_format is yaml")
        yaml_path = cfg.get("yaml_path", "openhab/yaml/knx.yaml")
        write_yaml(yaml_path, yaml_model)
        _retire_existing_model_files(
            (cfg.get("items_path"), cfg.get("things_path"), cfg.get("sitemaps_path")),
            active_paths=(yaml_path,),
        )
        logger.info("Successfully wrote openHAB 5.2 YAML configuration to %s", yaml_path)
    else:
        _export_legacy_model(items, sitemap, things, cfg)
        _retire_existing_model_files(
            (cfg.get("yaml_path", "openhab/yaml/knx.yaml"),),
            active_paths=(cfg.get("items_path"), cfg.get("things_path"), cfg.get("sitemaps_path")),
        )

    # export persistent
    private_persistence = ""
    if include_private_persistence and os.path.isfile("private_persistence"):
        private_persistence = open("private_persistence", "r", encoding="utf8").read()
    persist = """Strategies {
    everyMinute : "0 * * * * ?"
    everyHour : "0 0 * * * ?"
    everyDay : "0 0 0 * * ?"
    every2Minutes : "0 */2 * ? * *"
    }

    Items {
    """
    for i in export_to_influx:
        persist += f"{i}: strategy = everyUpdate\n"
    persist += private_persistence + "\n}"

    try:
        os.makedirs(os.path.dirname(cfg["influx_path"]), exist_ok=True)
        with open(cfg["influx_path"], "w", encoding="utf8") as f:
            f.write(persist)
        logger.info(
            f"Successfully wrote persistence file to {cfg['influx_path']} with {persist.count(chr(10)) + 1} lines"
        )
    except Exception as e:
        logger.error(f"Failed to write persistence file to {cfg['influx_path']}: {e}")
        raise

    fenster_rule = ""
    if FENSTERKONTAKTE:
        fenster_rule = "import org.openhab.core.model.script.ScriptServiceUtil\n\n"
    for i in FENSTERKONTAKTE:
        fenster_rule += f'var save_fk_count_{i["item_name"]} = 0 \n'
    fenster_rule += """\n    rule "fensterkontakt check"
    when
        Time cron "0 * * * * ? *"
    then
    """
    if FENSTERKONTAKTE:
        # Resolve against the live registry, not a DSL symbol linked while
        # the previous Item model was still active. Missing Items still fail.
        fenster_rule += "    val registry = ScriptServiceUtil.getItemRegistry()\n"
    for i in FENSTERKONTAKTE:
        fenster_rule += f'    if(registry.getItem("{i["item_name"]}").state == OPEN){{ \n'
        fenster_rule += f'         save_fk_count_{i["item_name"]} += 1\n'
        fenster_rule += f'         if(save_fk_count_{i["item_name"]} == 15) {{\n'
        fenster_rule += '             val telegramAction = getActions("telegram","telegram:telegramBot:Telegram_Bot"); \n'
        fenster_rule += f'             telegramAction.sendTelegram("{i["name"]} seit über 15 Minuten offen!");\n'
        fenster_rule += "         }\n"
        fenster_rule += "    } else { \n"
        fenster_rule += f'        save_fk_count_{i["item_name"]} = 0; \n'
        fenster_rule += "    } \n"
    fenster_rule += """\n    end
    """
    try:
        os.makedirs(os.path.dirname(cfg["fenster_path"]), exist_ok=True)
        with open(cfg["fenster_path"], "w", encoding="utf8") as f:
            f.write(fenster_rule)
        logger.info(
            f"Successfully wrote window rule file to {cfg['fenster_path']} with {fenster_rule.count(chr(10)) + 1} lines"
        )
    except Exception as e:
        logger.error(f"Failed to write window rule file to {cfg['fenster_path']}: {e}")
        # This is not critical, so we don't raise an exception


def main(configuration=None):
    """Main function"""
    logging.basicConfig()
    cfg = configuration if configuration is not None else config
    include_yaml_model = str(cfg.get("output_format", "legacy")).casefold() == "yaml"
    generated = gen_building(include_yaml_model=include_yaml_model)
    if include_yaml_model:
        items, sitemap, things, yaml_model = generated
    else:
        items, sitemap, things = generated
        yaml_model = None
    check_unused_addresses()
    export_output(
        items,
        sitemap,
        things,
        configuration=configuration,
        yaml_model=yaml_model,
    )
    return {"things": things, "yaml_model": yaml_model}


if __name__ == "__main__":
    main()
