# Learns which stations are next to each other. Run: python manage.py build_network
#
# Every running train lists its stops in order. Two stations that follow each
# other in that list are joined by a Connection. Running it again later adds
# links that were missing, because different trains are running each time.
from pathlib import Path

from django.conf import settings
from django.contrib.gis.db.models.functions import Distance
from django.contrib.gis.geos import LineString
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from stations import network, rail_api
from stations.models import Connection, Station

SAMPLES = Path(settings.BASE_DIR) / "data" / "samples"


class Command(BaseCommand):
    help = "Builds the rail network from the stop lists of running trains"

    def add_arguments(self, parser):
        parser.add_argument("--samples", action="store_true", help="Read data/samples instead of the API")

    def get_stop_lists(self, use_samples):
        # One list of station codes for each train
        if use_samples:
            files = sorted(SAMPLES.glob("movements_*.xml"))
            return [rail_api.parse_movements(path.read_text(encoding="utf-8")) for path in files]

        # Irish Rail wants the date written like 06 Dec 2026
        today = timezone.localdate().strftime("%d %b %Y")
        stop_lists = []
        trains = rail_api.parse_trains(rail_api.fetch("getCurrentTrainsXML"))
        for train in trains:
            try:
                xml_text = rail_api.fetch("getTrainMovementsXML", TrainId=train["code"], TrainDate=today)
            except Exception as error:
                self.stderr.write(f"Skipped {train['code']}: {error}")
                continue
            stop_lists.append(rail_api.parse_movements(xml_text))
        return stop_lists

    @transaction.atomic
    def handle(self, *args, **options):
        stations = {station.code: station for station in Station.objects.all()}
        before = Connection.objects.count()

        # Collect each pair of neighbouring stations once
        pairs = set()
        for stops in self.get_stop_lists(options["samples"]):
            # Keep only real stations. Signal points and junction codes are dropped.
            known = [stations[code] for code in stops if code in stations]
            for first, second in zip(known, known[1:]):
                if first.pk == second.pk:
                    continue
                # The lower id always goes first, so A to B and B to A are one pair
                if first.pk > second.pk:
                    first, second = second, first
                pairs.add((first, second))

        for first, second in pairs:
            Connection.objects.get_or_create(
                from_station=first,
                to_station=second,
                defaults={
                    "track": LineString(first.location, second.location, srid=4326),
                    "length_m": 0,
                },
            )

        # PostGIS measures every new link in metres over the earth
        links = Connection.objects.filter(length_m=0).annotate(
            measured=Distance("from_station__location", "to_station__location")
        )
        for link in links:
            link.length_m = link.measured.m
        Connection.objects.bulk_update(links, ["length_m"])

        # Direct links that duplicate two shorter ones are removed
        removed = network.remove_shortcuts()

        total = Connection.objects.count()
        self.stdout.write(
            self.style.SUCCESS(
                f"{total - before} new links, {removed} shortcuts removed. {total} links in total."
            )
        )

