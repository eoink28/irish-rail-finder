# Talks to the Irish Rail realtime API and turns its XML into plain Python data
import re
import xml.etree.ElementTree as ET

import requests

BASE_URL = "http://api.irishrail.ie/realtime/realtime.asmx"
# Every tag in the XML starts with this namespace
NS = "{http://api.irishrail.ie/realtime/}"


def fetch(endpoint, **params):
    # Calls one endpoint and returns the XML text. Raises if the API is down.
    response = requests.get(f"{BASE_URL}/{endpoint}", params=params, timeout=20)
    response.raise_for_status()
    return response.text


def read_rows(xml_text, tag):
    # Turns every <tag> block into a dict of field name to text.
    root = ET.fromstring(xml_text.encode("utf-8"))
    rows = []
    for item in root.findall(NS + tag):
        rows.append({child.tag.replace(NS, ""): (child.text or "").strip() for child in item})
    return rows


def parse_stations(xml_text):
    # Stations with a real position. A few rows in the API have 0, 0.
    stations = []
    for row in read_rows(xml_text, "objStation"):
        lat = float(row["StationLatitude"] or 0)
        lng = float(row["StationLongitude"] or 0)
        if lat == 0 or lng == 0:
            continue
        stations.append(
            {
                "name": row["StationDesc"],
                "code": row["StationCode"].upper(),
                "lat": lat,
                "lng": lng,
            }
        )
    return stations


def parse_station_codes(xml_text):
    # Just the codes. Used for the DART, mainline and suburban lists.
    return {row["StationCode"].upper() for row in read_rows(xml_text, "objStation")}


def train_type_from_code(train_code, text=""):
    # Enterprise trains run between Dublin and Belfast, so Belfast gives them away
    if "belfast" in text.lower():
        return "enterprise"
    # Otherwise the first letter of the train code gives the kind of train
    letter = train_code.strip().upper()[:1]
    if letter == "E":
        return "dart"
    if letter == "A":
        return "intercity"
    return "commuter"


# Matches text like (13 mins late) or (-4 mins late)
DELAY_PATTERN = re.compile(r"\((-?\d+) mins? late\)")
# Matches 13:00 - Dublin Heuston to Cork (6 mins late)
ROUTE_PATTERN = re.compile(r"(\d\d:\d\d) - (.+?) to (.+?) \(")
# Matches Departed Thurles next stop Limerick Junction
PROGRESS_PATTERN = re.compile(r"^(.*?)(?: next stop (.+))?$")


def parse_trains(xml_text):
    # Running trains that have a real position. Status R means on its way.
    trains = []
    for row in read_rows(xml_text, "objTrainPositions"):
        if row["TrainStatus"] != "R":
            continue
        # Some running trains report a position of 0, 0, which is not real
        if float(row["TrainLatitude"] or 0) == 0 or float(row["TrainLongitude"] or 0) == 0:
            continue
        # The delay, route and next stop are only given inside the public message.
        # Its lines are the train code, the route, then where the train is, split
        # by the two characters backslash and n.
        message = row["PublicMessage"]
        lines = message.split("\\n")
        where = lines[2].strip() if len(lines) > 2 else ""
        delay = DELAY_PATTERN.search(message)
        route = ROUTE_PATTERN.search(message)
        progress = PROGRESS_PATTERN.match(where)
        trains.append(
            {
                "code": row["TrainCode"],
                "type": train_type_from_code(row["TrainCode"], message),
                "direction": row["Direction"],
                "delay_min": int(delay.group(1)) if delay else 0,
                "lat": float(row["TrainLatitude"]),
                "lng": float(row["TrainLongitude"]),
                "start_time": route.group(1) if route else "",
                "origin": route.group(2) if route else "",
                "destination": route.group(3) if route else "",
                "status": progress.group(1),
                "next_stop": progress.group(2) or "",
            }
        )
    return trains


def parse_movements(xml_text):
    # The stop codes of one train, in order. Includes stations the train
    # passes through without stopping.
    rows = read_rows(xml_text, "objTrainMovements")
    rows.sort(key=lambda row: int(row["LocationOrder"]))
    return [row["LocationCode"].upper() for row in rows]


def parse_board(xml_text):
    # The next trains at one station, the soonest first
    board = []
    for row in read_rows(xml_text, "objStationData"):
        # Irish Rail gives 00:00 for a time that does not apply, such as the
        # arrival of a train that starts here. Then the departure time is used.
        arrives = row["Exparrival"]
        if arrives in ("", "00:00"):
            arrives = row["Expdepart"]
        board.append(
            {
                "code": row["Traincode"],
                "origin": row["Origin"],
                "destination": row["Destination"],
                "due_min": int(row["Duein"] or 0),
                "late_min": int(row["Late"] or 0),
                "arrives": arrives,
                "departs": row["Expdepart"],
                "direction": row["Direction"],
                "type": train_type_from_code(row["Traincode"], row["Origin"] + " " + row["Destination"]),
            }
        )
    board.sort(key=lambda train: train["due_min"])
    return board
