# Finds a photo of a station on Wikipedia, using the station's position
import re

import requests

API_URL = "https://en.wikipedia.org/w/api.php"
# Wikipedia asks every app to say who it is
HEADERS = {"User-Agent": "IrishRailFinder/2.0 (TU Dublin student project)"}
# Station articles have station or halt in the title, such as Connolly station
STATION_TITLE = re.compile(r"\b(station|halt)\b", re.IGNORECASE)


def nearby_pages(lat, lng):
    # Articles within 1 km of the point, nearest first, with a photo where they have one
    params = {
        "action": "query",
        "format": "json",
        "generator": "geosearch",
        "ggscoord": f"{lat}|{lng}",
        "ggsradius": 1000,
        "ggslimit": 20,
        "prop": "pageimages",
        "piprop": "thumbnail",
        "pithumbsize": 480,
    }
    response = requests.get(API_URL, params=params, headers=HEADERS, timeout=10)
    response.raise_for_status()
    pages = response.json().get("query", {}).get("pages", {})
    # The index field is the order of distance from the point
    return sorted(pages.values(), key=lambda page: page.get("index", 0))


def pick_station_photo(pages):
    # The nearest article about a station that has a photo, or None
    for page in pages:
        if STATION_TITLE.search(page["title"]) and "thumbnail" in page:
            return {
                "title": page["title"],
                "image": page["thumbnail"]["source"],
                "page": "https://en.wikipedia.org/wiki/" + page["title"].replace(" ", "_"),
            }
    return None
