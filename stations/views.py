# API endpoints and the map page
import json
import math
from datetime import timedelta

from django.contrib.gis.db.models import Collect
from django.contrib.gis.geos import LineString, Point
from django.core.cache import cache
from django.db.models import Avg, Count, Exists, Min, OuterRef, Q
from django.shortcuts import render
from django.utils import timezone
from django.views.decorators.csrf import ensure_csrf_cookie
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny
from rest_framework.exceptions import NotFound, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from . import network, rail_api, wikipedia
from .models import Connection, FavouriteStation, Station, TrainSnapshot
from .serializers import ConnectionSerializer, FavouriteSerializer, StationSerializer
from .spatial import ConvexHull, bearing_degrees

# The live API is only asked again after this many seconds
CACHE_SECONDS = 10
# Station photos hardly ever change, so they are kept for a week
PHOTO_SECONDS = 7 * 24 * 3600
# Rough average speed, used for journey time estimates
AVERAGE_SPEED_KMH = 70
TRAIN_TYPES = ["dart", "intercity", "enterprise", "commuter"]
# What the map page gets for each live train
TRAIN_FIELDS = ["code", "type", "delay_min", "start_time", "origin", "destination", "status", "next_stop"]


def feature(geometry, properties):
    # One GeoJSON feature from a GEOS geometry and a dict of properties
    return {"type": "Feature", "geometry": json.loads(geometry.geojson), "properties": properties}


def minutes_for(metres):
    # Rough travel time for a distance along the track at the average speed
    return round(metres / 1000 / AVERAGE_SPEED_KMH * 60)


@ensure_csrf_cookie
def map_page(request):
    # Shows the map page
    return render(request, "app.html")


def read_number(request, name, default=None, minimum=None, maximum=None):
    # Reads a number from the URL and returns a 400 error if it is bad.
    raw = request.query_params.get(name)
    if raw in (None, ""):
        if default is None:
            raise ValidationError({name: "This parameter is required."})
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValidationError({name: "Must be a number."})
    if not math.isfinite(value):
        raise ValidationError({name: "Must be a normal number."})
    if minimum is not None and value < minimum:
        raise ValidationError({name: f"Must be at least {minimum}."})
    if maximum is not None and value > maximum:
        raise ValidationError({name: f"Must be at most {maximum}."})
    return value


def read_train_type(request):
    # Optional filter, one of the four train types
    train_type = request.query_params.get("type")
    if train_type and train_type not in TRAIN_TYPES:
        raise ValidationError({"type": "Use " + ", ".join(TRAIN_TYPES) + "."})
    return train_type


def get_station(request, name):
    # Finds the station whose id is in the URL, or returns a 400 or 404.
    station_id = int(read_number(request, name, minimum=1))
    try:
        return Station.objects.get(pk=station_id)
    except Station.DoesNotExist:
        raise NotFound({name: "No station with this id."})


def cached_call(key, load):
    # Returns a recent answer if there is one. If the API is down, returns the
    # last good answer and marks it stale.
    fresh = cache.get(key)
    if fresh is not None:
        return fresh, False
    try:
        data = load()
    except Exception:
        old = cache.get(key + ":old")
        if old is None:
            raise
        return old, True
    cache.set(key, data, CACHE_SECONDS)
    cache.set(key + ":old", data, 3600)
    return data, False


class StationViewSet(viewsets.ReadOnlyModelViewSet):
    # Stations that at least one rail link reaches. Irish Rail also lists stations
    # on closed lines, and those are left out.
    queryset = Station.objects.filter(
        Exists(Connection.objects.filter(Q(from_station=OuterRef("pk")) | Q(to_station=OuterRef("pk"))))
    )
    serializer_class = StationSerializer
    filterset_fields = ["is_dart", "is_mainline", "is_suburban"]

    @extend_schema(
        parameters=[OpenApiParameter("count", int, description="How many trains, 1 to 20. Default 4.")],
        description="The next trains at a station, live from Irish Rail.",
    )
    @action(detail=True, methods=["get"])
    def board(self, request, pk=None):
        station = self.get_object()
        count = int(read_number(request, "count", default=4, minimum=1, maximum=20))
        try:
            xml_text, stale = cached_call(
                f"board:{station.code}",
                lambda: rail_api.fetch("getStationDataByCodeXML", StationCode=station.code),
            )
        except Exception:
            return Response({"detail": "Irish Rail is not responding."}, status=502)
        # The parser sorts by minutes until due, so these are the next trains
        trains = rail_api.parse_board(xml_text)[:count]
        return Response({"station": station.name, "stale": stale, "trains": trains})

    @extend_schema(description="A photo of the station from Wikipedia, found by its position. Photo is null if there is none.")
    @action(detail=True, methods=["get"])
    def photo(self, request, pk=None):
        station = self.get_object()
        key = f"photo:{station.code}"
        found = cache.get(key)
        if found is None:
            try:
                pages = wikipedia.nearby_pages(station.location.y, station.location.x)
            except Exception:
                return Response({"detail": "Wikipedia is not responding."}, status=502)
            # A station with no photo is kept too, so Wikipedia is only asked once a week
            found = {"station": station.name, "photo": wikipedia.pick_station_photo(pages)}
            cache.set(key, found, PHOTO_SECONDS)
        return Response(found)


class FavouriteViewSet(viewsets.ModelViewSet):
    # Create, read, update and delete for favourite stations. There is no
    # login: the X-Device-Id header says whose favourites they are, and each
    # browser only ever sees and changes its own.
    serializer_class = FavouriteSerializer
    authentication_classes = []
    permission_classes = [AllowAny]

    def device_id(self):
        value = self.request.headers.get("X-Device-Id", "").strip()
        if not 8 <= len(value) <= 64:
            raise ValidationError({"device": "Send an X-Device-Id header."})
        return value

    def get_queryset(self):
        # The API docs page builds this view without a request header
        if getattr(self, "swagger_fake_view", False):
            return FavouriteStation.objects.none()
        return FavouriteStation.objects.filter(device_id=self.device_id()).select_related("station")

    def perform_create(self, serializer):
        device = self.device_id()
        station = serializer.validated_data["station"]
        if FavouriteStation.objects.filter(device_id=device, station=station).exists():
            raise ValidationError({"station": "This station is already a favourite."})
        serializer.save(device_id=device)


class ConnectionViewSet(viewsets.ReadOnlyModelViewSet):
    # The rail links drawn as the lines on the map
    queryset = Connection.objects.all()
    serializer_class = ConnectionSerializer
    pagination_class = None


def snap_to_line(lat, lng):
    # Irish Rail positions are not always on the track, and the links on the map
    # are straight lines. The train is moved to the closest point on the nearest
    # link so it is drawn on the line. Far from every link it is left alone.
    link = network.nearest_link(lat, lng)
    if link is None:
        return lat, lng
    return link.snapped.y, link.snapped.x


def heading(lat, lng, train, places):
    # The way a train is facing, from its position towards the next stop.
    # If the next stop is a signal and not a station, the destination is used.
    for name in (train["next_stop"], train["destination"]):
        target = places.get(name.lower())
        if target is not None:
            return bearing_degrees(lat, lng, target.y, target.x)
    return None


class LiveTrainsView(APIView):
    @extend_schema(
        parameters=[OpenApiParameter("type", str, enum=TRAIN_TYPES, description="Only this type of train.")],
        description="Every running train right now, live from Irish Rail.",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        train_type = read_train_type(request)
        try:
            xml_text, stale = cached_call("trains", lambda: rail_api.fetch("getCurrentTrainsXML"))
        except Exception:
            return Response({"detail": "Irish Rail is not responding."}, status=502)

        # Station positions by name, used to point each arrow at the next stop
        places = {station.name.lower(): station.location for station in Station.objects.all()}

        features = []
        for train in rail_api.parse_trains(xml_text):
            if train_type and train["type"] != train_type:
                continue
            lat, lng = snap_to_line(train["lat"], train["lng"])
            properties = {key: train[key] for key in TRAIN_FIELDS}
            properties["bearing"] = heading(lat, lng, train, places)
            features.append(feature(Point(lng, lat, srid=4326), properties))
        return Response({"type": "FeatureCollection", "stale": stale, "features": features})


def recent_readings(request):
    # Readings from the last few hours, of one train type if asked
    hours = read_number(request, "hours", default=2, minimum=0.5, maximum=168)
    train_type = read_train_type(request)
    readings = TrainSnapshot.objects.filter(captured_at__gte=timezone.now() - timedelta(hours=hours))
    if train_type:
        readings = readings.filter(train_type=train_type)
    return readings, hours


def reading_summary(readings):
    # How many readings there are and the time of the oldest. When the collector
    # has not been running for the whole window, the oldest is later than the window start.
    summary = readings.aggregate(count=Count("id"), since=Min("captured_at"))
    return {"readings": summary["count"], "since": summary["since"]}


class TrackDelaysView(APIView):
    @extend_schema(
        parameters=[
            OpenApiParameter("hours", float, description="How far back to look, 0.5 to 168. Default 2."),
            OpenApiParameter("type", str, enum=TRAIN_TYPES, description="Only this type of train."),
        ],
        description="Average train delay on each stretch of track between two stations.",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        readings, hours = recent_readings(request)

        # Each reading already knows its stretch of track, so the database
        # groups by stretch and averages the delay
        matched = readings.filter(connection__isnull=False)
        stretches = matched.values("connection").annotate(average_delay=Avg("delay_min"), readings=Count("id"))
        links = Connection.objects.select_related("from_station", "to_station").in_bulk(
            [stretch["connection"] for stretch in stretches]
        )

        features = []
        for stretch in stretches:
            link = links[stretch["connection"]]
            properties = {
                "name": str(link),
                "average_delay": round(stretch["average_delay"], 1),
                "readings": stretch["readings"],
            }
            features.append(feature(link.track, properties))
        return Response(
            {"type": "FeatureCollection", "hours": hours, **reading_summary(matched), "features": features}
        )


class JourneyView(APIView):
    @extend_schema(
        parameters=[
            OpenApiParameter("from_id", int, required=True, description="Id of the start station."),
            OpenApiParameter("to_id", int, required=True, description="Id of the end station."),
        ],
        description="The shortest route along the rail network between two stations.",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        start = get_station(request, "from_id")
        end = get_station(request, "to_id")
        if start.pk == end.pk:
            raise ValidationError({"to_id": "Pick two different stations."})

        graph = network.load_graph()
        route = network.shortest_route(graph, start.pk, end.pk)
        if route is None:
            raise NotFound({"detail": "No rail route found between these stations."})

        stations = Station.objects.in_bulk(route)
        ordered = [stations[pk] for pk in route]
        metres = network.route_length_m(graph, route)
        line = LineString([station.location for station in ordered], srid=4326)

        # A rough time at each stop, like a timetable: the time for the part of
        # the route from the start up to that stop
        timetable = []
        for index, station in enumerate(ordered):
            so_far = network.route_length_m(graph, route[: index + 1])
            timetable.append({"name": station.name, "minutes": minutes_for(so_far)})
        return Response(
            {
                "from": start.name,
                "to": end.name,
                "stops": [station.name for station in ordered],
                "timetable": timetable,
                "distance_km": round(metres / 1000, 1),
                "minutes": minutes_for(metres),
                "route": feature(line, {}),
            }
        )


class ReachView(APIView):
    @extend_schema(
        parameters=[
            OpenApiParameter("station_id", int, required=True, description="Id of the start station."),
            OpenApiParameter("km", float, description="Distance along the track, 5 to 500. Default 100."),
        ],
        description="Every station within a distance along the track, with one shape drawn around them.",
        responses=OpenApiTypes.OBJECT,
    )
    def get(self, request):
        start = get_station(request, "station_id")
        km = read_number(request, "km", default=100, minimum=5, maximum=500)

        graph = network.load_graph()
        reachable = network.stations_within(graph, start.pk, km * 1000)
        stations = Station.objects.filter(pk__in=reachable)

        # PostGIS gathers the stations and draws the smallest shape around them
        hull = stations.aggregate(shape=ConvexHull(Collect("location")))["shape"]
        # Fewer than three stations make a point or a line, which is not drawn
        shape = None
        if hull is not None and hull.geom_type == "Polygon":
            shape = feature(hull, {})

        # Each station gets its distance along the track and a rough time
        features = StationSerializer(stations, many=True).data["features"]
        for station in features:
            metres = reachable[station["properties"]["id"]]
            station["properties"]["distance_km"] = round(metres / 1000, 1)
            station["properties"]["minutes"] = minutes_for(metres)
        return Response(
            {
                "station": start.name,
                "km": km,
                "count": len(features),
                "shape": shape,
                "stations": {"type": "FeatureCollection", "features": features},
            }
        )
