# Loads every station from the Irish Rail API. Run: python manage.py load_stations
from pathlib import Path

from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.db import transaction

from stations import rail_api
from stations.models import Station

SAMPLES = Path(settings.BASE_DIR) / "data" / "samples"


def get_xml(endpoint, sample_name, use_samples, **params):
    # Reads a saved sample file, or calls the live API
    if use_samples:
        return (SAMPLES / sample_name).read_text(encoding="utf-8")
    return rail_api.fetch(endpoint, **params)


class Command(BaseCommand):
    help = "Loads all stations from the Irish Rail API"

    def add_arguments(self, parser):
        # Lets the command run without internet, using the saved XML files
        parser.add_argument("--samples", action="store_true", help="Read data/samples instead of the API")

    # All or nothing, so a failure cannot leave half loaded data
    @transaction.atomic
    def handle(self, *args, **options):
        use_samples = options["samples"]

        everything = rail_api.parse_stations(get_xml("getAllStationsXML", "stations.xml", use_samples))

        # The API has a separate list for each type of station
        dart = rail_api.parse_station_codes(
            get_xml("getAllStationsXML_WithStationType", "stations_dart.xml", use_samples, StationType="D")
        )
        mainline = rail_api.parse_station_codes(
            get_xml("getAllStationsXML_WithStationType", "stations_mainline.xml", use_samples, StationType="M")
        )
        suburban = rail_api.parse_station_codes(
            get_xml("getAllStationsXML_WithStationType", "stations_suburban.xml", use_samples, StationType="S")
        )

        # update_or_create means the command can be run again safely
        for item in everything:
            Station.objects.update_or_create(
                code=item["code"],
                defaults={
                    "name": item["name"],
                    "location": Point(item["lng"], item["lat"], srid=4326),
                    "is_dart": item["code"] in dart,
                    "is_mainline": item["code"] in mainline,
                    "is_suburban": item["code"] in suburban,
                },
            )

        self.stdout.write(self.style.SUCCESS(f"Loaded {Station.objects.count()} stations."))
