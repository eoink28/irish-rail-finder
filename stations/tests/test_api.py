# Tests for the API client, the import commands and the endpoints.
# They run against a real PostGIS database and the real sample XML in data/samples.
import json
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import LineString, Point
from django.core.cache import cache
from django.core.management import call_command
from django.db import connection
from django.utils import timezone
from rest_framework.test import APITestCase

from stations import network, rail_api, views, wikipedia
from stations.models import Connection, Station, TrainSnapshot
from stations.spatial import bearing_degrees

SAMPLES = Path(settings.BASE_DIR) / "data" / "samples"


def sample(name):
    return (SAMPLES / name).read_text(encoding="utf-8")


def sample_trains():
    # The running trains in the sample, by train code
    return {train["code"]: train for train in rail_api.parse_trains(sample("trains.xml"))}


# Reading the XML from the Irish Rail API
class ParserTests(APITestCase):
    def test_stations_skip_bad_positions(self):
        stations = rail_api.parse_stations(sample("stations.xml"))
        codes = [station["code"] for station in stations]
        self.assertEqual(len(stations), 167)
        self.assertIn("CNLLY", codes)
        # Moira has a position of 0, 0 in the API
        self.assertNotIn("MOIRA", codes)
        # Some codes come with spaces on the end in the XML
        for code in codes:
            self.assertEqual(code, code.strip())

    def test_train_type_comes_from_first_letter(self):
        self.assertEqual(rail_api.train_type_from_code("E810"), "dart")
        self.assertEqual(rail_api.train_type_from_code("A214"), "intercity")
        self.assertEqual(rail_api.train_type_from_code("D812"), "commuter")
        self.assertEqual(rail_api.train_type_from_code("P714 "), "commuter")

    def test_belfast_trains_are_enterprise(self):
        # The code starts with A, but the Belfast service makes it an Enterprise
        self.assertEqual(rail_api.train_type_from_code("A152", "Dublin Connolly to Belfast"), "enterprise")

    def test_enterprise_trains_in_the_sample(self):
        trains = rail_api.parse_trains(sample("trains.xml"))
        codes = sorted(train["code"] for train in trains if train["type"] == "enterprise")
        self.assertEqual(codes, ["A152", "A153", "A154"])


    def test_bearing(self):
        # Due north, due east and due south of the start point
        self.assertEqual(bearing_degrees(53.0, -6.0, 54.0, -6.0), 0)
        self.assertEqual(bearing_degrees(53.0, -6.0, 53.0, -5.0), 90)
        self.assertEqual(bearing_degrees(53.0, -6.0, 52.0, -6.0), 180)

    def test_running_trains_only_with_real_positions(self):
        trains = rail_api.parse_trains(sample("trains.xml"))
        self.assertGreater(len(trains), 20)
        for train in trains:
            self.assertNotEqual(train["lat"], 0)
            self.assertIn(train["type"], ["dart", "intercity", "enterprise", "commuter"])

    def test_delay_is_read_from_the_message(self):
        trains = sample_trains()
        self.assertEqual(trains["A306"]["delay_min"], -1)
        self.assertEqual(trains["A223"]["delay_min"], 55)

    def test_route_and_progress_are_read_from_the_message(self):
        # 14:50 - Cork to Tralee, then Arrived Mallow next stop Banteer
        train = sample_trains()["A306"]
        self.assertEqual(train["start_time"], "14:50")
        self.assertEqual(train["origin"], "Cork")
        self.assertEqual(train["destination"], "Tralee")
        self.assertEqual(train["status"], "Arrived Mallow")
        self.assertEqual(train["next_stop"], "Banteer")

    def test_movements_are_in_order(self):
        codes = rail_api.parse_movements(sample("movements_P714.xml"))
        self.assertEqual(codes[0], "DGHDA")
        self.assertEqual(codes[-1], "CNLLY")

    def test_station_board(self):
        board = rail_api.parse_board(sample("board.xml"))
        self.assertEqual(len(board), 21)
        self.assertEqual(board[1]["type"], "dart")
        self.assertEqual(board[1]["origin"], "Greystones")
        self.assertEqual(board[1]["destination"], "Howth")
        self.assertEqual(board[1]["arrives"], "15:18")

    def test_board_is_soonest_first(self):
        dues = [train["due_min"] for train in rail_api.parse_board(sample("board.xml"))]
        self.assertEqual(dues, sorted(dues))

    def test_board_arrival_falls_back_to_departure(self):
        # D913 starts at Connolly, so Irish Rail gives 00:00 for its arrival
        board = {train["code"]: train for train in rail_api.parse_board(sample("board.xml"))}
        self.assertEqual(board["D913"]["arrives"], "15:17")


# Base class. Loads the real sample data so tests run on real stations
class LoadedTestCase(APITestCase):
    @classmethod
    def setUpTestData(cls):
        call_command("load_stations", "--samples")
        call_command("build_network", "--samples")

    def setUp(self):
        cache.clear()

    def station(self, code):
        return Station.objects.get(code=code)

    def link(self, first, second):
        # The rail link between two stations, whichever way round it was saved
        codes = [first, second]
        return Connection.objects.get(from_station__code__in=codes, to_station__code__in=codes)

    def add_reading(self, delay, train_type="commuter", minutes_ago=0, lat=53.35, lng=-6.25, link=None):
        # One saved train reading. With a link, the train sits in the middle of it.
        if link is not None:
            middle = link.track.interpolate(link.track.length / 2)
            lat, lng = middle.y, middle.x
        TrainSnapshot.objects.create(
            train_code="T1",
            train_type=train_type,
            delay_min=delay,
            location=Point(lng, lat, srid=4326),
            captured_at=timezone.now() - timedelta(minutes=minutes_ago),
            connection=link,
        )


class ImportTests(LoadedTestCase):
    def test_stations_loaded_with_types(self):
        self.assertEqual(Station.objects.count(), 167)
        self.assertTrue(self.station("HWTHJ").is_dart)
        self.assertTrue(self.station("CNLLY").is_mainline)
        self.assertFalse(self.station("DGHDA").is_dart)

    def test_stations_loader_can_run_twice(self):
        call_command("load_stations", "--samples")
        self.assertEqual(Station.objects.count(), 167)

    def test_network_links_neighbours(self):
        # Balbriggan to Skerries is about 6 km
        self.assertTrue(5000 < self.link("BBRGN", "SKRES").length_m < 8000)

    def test_shortcut_between_neighbours_is_removed(self):
        # Balbriggan, Skerries and Rush and Lusk are in a row. A direct link from
        # the first to the third runs over the same track as the other two.
        first, middle, last = self.station("BBRGN"), self.station("SKRES"), self.station("RLUSK")
        measured = Station.objects.filter(pk=last.pk).annotate(d=Distance("location", first.location)).get()
        shortcut = Connection.objects.create(
            from_station=first,
            to_station=last,
            track=LineString(first.location, last.location, srid=4326),
            length_m=measured.d.m,
        )
        removed = network.remove_shortcuts()
        self.assertEqual(removed, 1)
        self.assertFalse(Connection.objects.filter(pk=shortcut.pk).exists())
        # The two shorter links stay
        self.assertTrue(Connection.objects.filter(from_station=first, to_station=middle).exists())
        self.assertTrue(Connection.objects.filter(from_station=middle, to_station=last).exists())

    def test_network_has_no_shortcuts_after_a_build(self):
        self.assertEqual(network.remove_shortcuts(), 0)

    def test_network_loader_can_run_twice(self):
        before = Connection.objects.count()
        call_command("build_network", "--samples")
        self.assertEqual(Connection.objects.count(), before)

    def test_spatial_indexes_exist(self):
        with connection.cursor() as cursor:
            cursor.execute("SELECT indexdef FROM pg_indexes WHERE tablename = 'stations_station'")
            definitions = " ".join(row[0] for row in cursor.fetchall())
        self.assertIn("gist", definitions.lower())


class StationApiTests(LoadedTestCase):
    def linked_codes(self):
        # Codes of the stations that at least one connection touches
        stations = set(Connection.objects.values_list("from_station__code", flat=True))
        return stations | set(Connection.objects.values_list("to_station__code", flat=True))

    def test_list_is_geojson(self):
        data = self.client.get("/api/stations/").json()
        self.assertEqual(data["type"], "FeatureCollection")
        self.assertTrue(data["features"])

    def test_only_stations_with_a_train_link_are_listed(self):
        features = self.client.get("/api/stations/").json()["features"]
        listed = {f["properties"]["code"] for f in features}
        self.assertEqual(listed, self.linked_codes())
        # Campile is on a closed line, so nothing reaches it. It stays in the
        # database but is not shown.
        self.assertNotIn("CPILE", listed)
        self.assertTrue(Station.objects.filter(code="CPILE").exists())
        self.assertIn("CNLLY", listed)

    def test_filter_dart(self):
        data = self.client.get("/api/stations/?is_dart=true").json()
        self.assertTrue(data["features"])
        for feature in data["features"]:
            self.assertTrue(feature["properties"]["is_dart"])

    def test_cannot_change_stations_through_the_api(self):
        # Visitors are refused, and even a logged in user cannot write through the API
        self.assertEqual(self.client.post("/api/stations/", {"name": "x"}).status_code, 403)
        user = get_user_model().objects.create_user("tester", password="pass12345")
        self.client.force_login(user)
        self.assertEqual(self.client.post("/api/stations/", {"name": "x"}).status_code, 405)

    @patch("stations.views.rail_api.fetch")
    def test_board(self, fetch):
        fetch.return_value = sample("board.xml")
        station = self.station("CNLLY")
        data = self.client.get(f"/api/stations/{station.pk}/board/").json()
        self.assertEqual(data["station"], "Dublin Connolly")
        # The next 4 trains, soonest first
        self.assertEqual(len(data["trains"]), 4)
        self.assertEqual(data["trains"][0]["code"], "D913")
        self.assertIn("origin", data["trains"][0])

    @patch("stations.views.rail_api.fetch")
    def test_board_count(self, fetch):
        # The timetable tab asks for more trains than the popup
        fetch.return_value = sample("board.xml")
        station = self.station("CNLLY")
        data = self.client.get(f"/api/stations/{station.pk}/board/?count=10").json()
        self.assertEqual(len(data["trains"]), 10)
        self.assertEqual(self.client.get(f"/api/stations/{station.pk}/board/?count=50").status_code, 400)

    @patch("stations.views.rail_api.fetch", side_effect=OSError("down"))
    def test_board_when_api_is_down(self, fetch):
        station = self.station("CNLLY")
        self.assertEqual(self.client.get(f"/api/stations/{station.pk}/board/").status_code, 502)


class PhotoTests(LoadedTestCase):
    def mullingar_pages(self):
        # A real answer from Wikipedia for the area around Mullingar station
        data = json.loads(sample("wikipedia_mullingar.json"))
        return sorted(data["query"]["pages"].values(), key=lambda page: page.get("index", 0))

    def test_station_page_is_picked(self):
        # The nearest page is a GAA ground, so the station page is found by its title
        photo = wikipedia.pick_station_photo(self.mullingar_pages())
        self.assertEqual(photo["title"], "Mullingar railway station")
        self.assertIn("Mullingar_railway_station", photo["image"])
        self.assertEqual(photo["page"], "https://en.wikipedia.org/wiki/Mullingar_railway_station")

    def test_no_station_page_gives_none(self):
        pages = [page for page in self.mullingar_pages() if "station" not in page["title"]]
        self.assertIsNone(wikipedia.pick_station_photo(pages))

    @patch("stations.views.wikipedia.nearby_pages")
    def test_photo_is_cached(self, nearby):
        nearby.return_value = self.mullingar_pages()
        station = self.station("CNLLY")
        first = self.client.get(f"/api/stations/{station.pk}/photo/").json()
        second = self.client.get(f"/api/stations/{station.pk}/photo/").json()
        self.assertEqual(first["photo"]["title"], "Mullingar railway station")
        self.assertEqual(first, second)
        self.assertEqual(nearby.call_count, 1)

    @patch("stations.views.wikipedia.nearby_pages", side_effect=OSError("down"))
    def test_photo_when_wikipedia_is_down(self, nearby):
        station = self.station("CNLLY")
        self.assertEqual(self.client.get(f"/api/stations/{station.pk}/photo/").status_code, 502)


class LiveTrainsTests(LoadedTestCase):
    @patch("stations.views.rail_api.fetch")
    def test_live_trains(self, fetch):
        fetch.return_value = sample("trains.xml")
        data = self.client.get("/api/trains/live/").json()
        self.assertGreater(len(data["features"]), 20)
        self.assertFalse(data["stale"])

    @patch("stations.views.rail_api.fetch")
    def test_trains_have_a_heading(self, fetch):
        fetch.return_value = sample("trains.xml")
        features = self.client.get("/api/trains/live/").json()["features"]
        headings = [f["properties"]["bearing"] for f in features if f["properties"]["bearing"] is not None]
        # Most trains head for a known station. Every heading is a compass angle.
        self.assertGreater(len(headings), len(features) / 2)
        for heading in headings:
            self.assertTrue(0 <= heading < 360)

    def test_train_near_a_line_is_moved_onto_it(self):
        # A point about 1 km east of the line between Balbriggan and Skerries
        first, second = self.station("BBRGN"), self.station("SKRES")
        lat = (first.location.y + second.location.y) / 2
        lng = (first.location.x + second.location.x) / 2 + 0.015
        snapped_lat, snapped_lng = views.snap_to_line(lat, lng)
        snapped = Point(snapped_lng, snapped_lat, srid=4326)
        self.assertLess(self.link("BBRGN", "SKRES").track.distance(snapped), 0.000001)

    def test_train_far_from_every_line_is_not_moved(self):
        # Out in the Irish Sea, well over 5 km from any link
        self.assertEqual(views.snap_to_line(53.5, -5.5), (53.5, -5.5))

    @patch("stations.views.rail_api.fetch")
    def test_enterprise_filter(self, fetch):
        fetch.return_value = sample("trains.xml")
        features = self.client.get("/api/trains/live/?type=enterprise").json()["features"]
        self.assertEqual(len(features), 3)

    @patch("stations.views.rail_api.fetch")
    def test_filter_by_type(self, fetch):
        fetch.return_value = sample("trains.xml")
        data = self.client.get("/api/trains/live/?type=dart").json()
        self.assertTrue(data["features"])
        for feature in data["features"]:
            self.assertEqual(feature["properties"]["type"], "dart")

    def test_bad_type_is_rejected(self):
        self.assertEqual(self.client.get("/api/trains/live/?type=steam").status_code, 400)

    @patch("stations.views.rail_api.fetch")
    def test_answer_is_cached(self, fetch):
        fetch.return_value = sample("trains.xml")
        self.client.get("/api/trains/live/")
        self.client.get("/api/trains/live/")
        self.assertEqual(fetch.call_count, 1)

    @patch("stations.views.rail_api.fetch")
    def test_old_answer_used_when_api_fails(self, fetch):
        fetch.return_value = sample("trains.xml")
        self.client.get("/api/trains/live/")
        # Simulate the cache running out, then the API going down
        cache.delete("trains")
        fetch.side_effect = OSError("down")
        data = self.client.get("/api/trains/live/").json()
        self.assertTrue(data["stale"])
        self.assertTrue(data["features"])

    @patch("stations.views.rail_api.fetch", side_effect=OSError("down"))
    def test_error_when_api_down_and_nothing_saved(self, fetch):
        self.assertEqual(self.client.get("/api/trains/live/").status_code, 502)


class TrackDelayTests(LoadedTestCase):
    def test_average_delay_on_each_stretch(self):
        north = self.link("BBRGN", "SKRES")
        self.add_reading(4, link=north)
        self.add_reading(8, link=north)
        self.add_reading(1, link=self.link("SKRES", "RLUSK"))
        data = self.client.get("/api/delays/track/").json()
        stretches = {feature["properties"]["name"]: feature["properties"] for feature in data["features"]}
        self.assertEqual(len(stretches), 2)
        balbriggan = next(value for name, value in stretches.items() if "Balbriggan" in name)
        self.assertEqual(balbriggan["average_delay"], 6.0)
        self.assertEqual(balbriggan["readings"], 2)
        self.assertEqual(data["features"][0]["geometry"]["type"], "LineString")
        # The page shows how many readings there are and how far back they go
        self.assertEqual(data["readings"], 3)
        self.assertIsNotNone(data["since"])

    def test_readings_off_the_network_are_left_out(self):
        # Out in the Irish Sea, so not on any stretch
        self.add_reading(30, lat=53.5, lng=-5.5)
        self.assertEqual(self.client.get("/api/delays/track/").json()["features"], [])

    def test_window_and_type_filter(self):
        link = self.link("BBRGN", "SKRES")
        self.add_reading(4, minutes_ago=300, link=link)
        self.add_reading(9, train_type="intercity", link=link)
        self.assertEqual(len(self.client.get("/api/delays/track/?hours=2&type=commuter").json()["features"]), 0)
        self.assertEqual(len(self.client.get("/api/delays/track/?hours=6&type=commuter").json()["features"]), 1)

    def test_bad_values_are_rejected(self):
        self.assertEqual(self.client.get("/api/delays/track/?hours=0").status_code, 400)
        self.assertEqual(self.client.get("/api/delays/track/?type=steam").status_code, 400)


class CollectorTests(LoadedTestCase):
    @patch("stations.management.commands.collect_trains.rail_api.fetch")
    def test_collector_saves_one_reading_per_train(self, fetch):
        fetch.return_value = sample("trains.xml")
        call_command("collect_trains", "--once")
        self.assertEqual(TrainSnapshot.objects.count(), len(rail_api.parse_trains(sample("trains.xml"))))
        # Trains on the sample network are matched to a stretch of track. Trains
        # on lines the sample does not have are not.
        self.assertTrue(TrainSnapshot.objects.filter(connection__isnull=False).exists())
        self.assertTrue(TrainSnapshot.objects.filter(connection__isnull=True).exists())

    @patch("stations.management.commands.collect_trains.rail_api.fetch", side_effect=OSError("down"))
    def test_collector_survives_a_failed_call(self, fetch):
        call_command("collect_trains", "--once")
        self.assertEqual(TrainSnapshot.objects.count(), 0)


class JourneyTests(LoadedTestCase):
    def journey(self, start, end):
        return self.client.get(
            f"/api/journey/?from_id={self.station(start).pk}&to_id={self.station(end).pk}"
        )

    def test_route_follows_the_stations(self):
        data = self.journey("DGHDA", "CNLLY").json()
        self.assertEqual(data["stops"][0], "Drogheda")
        self.assertEqual(data["stops"][-1], "Dublin Connolly")
        self.assertIn("Balbriggan", data["stops"])
        self.assertEqual(data["route"]["geometry"]["type"], "LineString")

    def test_distance_and_time(self):
        data = self.journey("DGHDA", "CNLLY").json()
        self.assertTrue(45 < data["distance_km"] < 55)
        self.assertGreater(data["minutes"], 30)

    def test_timetable_has_a_time_for_every_stop(self):
        data = self.journey("DGHDA", "CNLLY").json()
        timetable = data["timetable"]
        self.assertEqual([stop["name"] for stop in timetable], data["stops"])
        self.assertEqual(timetable[0]["minutes"], 0)
        self.assertEqual(timetable[-1]["minutes"], data["minutes"])
        # Times only go up along the route
        minutes = [stop["minutes"] for stop in timetable]
        self.assertEqual(minutes, sorted(minutes))

    def test_same_station_is_rejected(self):
        self.assertEqual(self.journey("CNLLY", "CNLLY").status_code, 400)

    def test_no_route(self):
        # Mallow is not in the sample network, so nothing links to it
        data = self.journey("DGHDA", "MLLOW")
        self.assertEqual(data.status_code, 404)

    def test_missing_and_unknown_ids(self):
        known = self.station("CNLLY").pk
        self.assertEqual(self.client.get(f"/api/journey/?from_id={known}").status_code, 400)
        self.assertEqual(self.client.get(f"/api/journey/?from_id={known}&to_id=999999").status_code, 404)


class ReachTests(LoadedTestCase):
    def reach(self, code, km):
        return self.client.get(f"/api/reach/?station_id={self.station(code).pk}&km={km}")

    def test_reach_grows_with_distance(self):
        small = self.reach("CNLLY", 10).json()
        large = self.reach("CNLLY", 60).json()
        self.assertLess(small["count"], large["count"])

    def test_shape_is_a_polygon(self):
        data = self.reach("CNLLY", 60).json()
        self.assertEqual(data["shape"]["geometry"]["type"], "Polygon")

    def test_every_station_is_within_the_distance(self):
        data = self.reach("CNLLY", 30).json()
        for feature in data["stations"]["features"]:
            self.assertLessEqual(feature["properties"]["distance_km"], 30)

    def test_every_station_has_a_rough_time(self):
        data = self.reach("CNLLY", 30).json()
        for feature in data["stations"]["features"]:
            properties = feature["properties"]
            # 70 km/h is a little over 1 km a minute
            self.assertAlmostEqual(properties["minutes"], properties["distance_km"] / 70 * 60, delta=1)

    def test_start_station_always_included(self):
        data = self.reach("CNLLY", 5).json()
        self.assertGreaterEqual(data["count"], 1)

    def test_bad_distance(self):
        self.assertEqual(self.reach("CNLLY", 1).status_code, 400)


class PageTests(LoadedTestCase):
    def test_map_page(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="map"')
        self.assertContains(response, "viewport")
        self.assertContains(response, "manifest")

    def test_page_has_timetable_tab_and_about_links(self):
        response = self.client.get("/")
        self.assertContains(response, 'id="pane-timetable"')
        self.assertContains(response, "https://x.com/irishrail")

    def test_manifest(self):
        response = self.client.get("/manifest.webmanifest")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["display"], "standalone")

    def test_service_worker_is_served_from_the_root(self):
        response = self.client.get("/sw.js")
        self.assertEqual(response.status_code, 200)
        self.assertIn("javascript", response["Content-Type"])
        self.assertEqual(response["Service-Worker-Allowed"], "/")

    def test_api_docs(self):
        self.assertEqual(self.client.get("/api/docs/").status_code, 200)
        schema = self.client.get("/api/schema/")
        self.assertIn(b"/api/delays/track/", schema.content)
        self.assertIn(b"/api/journey/", schema.content)


class FavouriteTests(LoadedTestCase):
    # Two pretend browsers, each with its own id
    PHONE = {"HTTP_X_DEVICE_ID": "phone-1234"}
    LAPTOP = {"HTTP_X_DEVICE_ID": "laptop-5678"}

    def add(self, code, note="", device=None):
        station = self.station(code)
        return self.client.post(
            "/api/favourites/",
            {"station": station.pk, "note": note},
            content_type="application/json",
            **(device or self.PHONE),
        )

    def test_create_and_list(self):
        response = self.add("BBRGN", "Home")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["station_name"], "Balbriggan")
        listed = self.client.get("/api/favourites/", **self.PHONE).json()
        self.assertEqual([favourite["note"] for favourite in listed], ["Home"])

    def test_each_browser_only_sees_its_own(self):
        self.add("BBRGN")
        self.add("SKRES", device=self.LAPTOP)
        names = [favourite["station_name"] for favourite in self.client.get("/api/favourites/", **self.PHONE).json()]
        self.assertEqual(names, ["Balbriggan"])

    def test_update_note(self):
        favourite = self.add("BBRGN").json()
        response = self.client.patch(
            f"/api/favourites/{favourite['id']}/", {"note": "Work"}, content_type="application/json", **self.PHONE
        )
        self.assertEqual(response.json()["note"], "Work")

    def test_delete(self):
        favourite = self.add("BBRGN").json()
        self.assertEqual(self.client.delete(f"/api/favourites/{favourite['id']}/", **self.PHONE).status_code, 204)
        self.assertEqual(self.client.get("/api/favourites/", **self.PHONE).json(), [])

    def test_another_browser_cannot_change_or_delete_it(self):
        favourite = self.add("BBRGN").json()
        url = f"/api/favourites/{favourite['id']}/"
        self.assertEqual(self.client.delete(url, **self.LAPTOP).status_code, 404)
        self.assertEqual(
            self.client.patch(url, {"note": "x"}, content_type="application/json", **self.LAPTOP).status_code, 404
        )

    def test_same_station_twice_is_rejected(self):
        self.add("BBRGN")
        self.assertEqual(self.add("BBRGN").status_code, 400)

    def test_missing_device_id_is_rejected(self):
        self.assertEqual(self.client.get("/api/favourites/").status_code, 400)
