# Saves where every running train is, once a minute. Run: python manage.py collect_trains
# The delays along the track are worked out from these readings.
import time
from datetime import timedelta

from django.contrib.gis.geos import Point
from django.core.management.base import BaseCommand
from django.utils import timezone

from stations import network, rail_api
from stations.models import TrainSnapshot

# Readings older than this are deleted so the table stays small
KEEP_DAYS = 14


def save_snapshot():
    # One reading of every running train. Returns how many were saved.
    now = timezone.now()
    trains = rail_api.parse_trains(rail_api.fetch("getCurrentTrainsXML"))
    TrainSnapshot.objects.bulk_create(
        [
            TrainSnapshot(
                train_code=train["code"],
                train_type=train["type"],
                direction=train["direction"],
                delay_min=train["delay_min"],
                location=Point(train["lng"], train["lat"], srid=4326),
                captured_at=now,
                connection=network.nearest_link(train["lat"], train["lng"]),
            )
            for train in trains
        ]
    )
    TrainSnapshot.objects.filter(captured_at__lt=now - timedelta(days=KEEP_DAYS)).delete()
    return len(trains)


class Command(BaseCommand):
    help = "Saves the position and delay of every running train, every minute"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="Save one reading and stop")
        parser.add_argument("--every", type=int, default=60, help="Seconds between readings")

    def handle(self, *args, **options):
        while True:
            # A failed call must not stop the collector
            try:
                count = save_snapshot()
                self.stdout.write(f"{timezone.localtime():%H:%M:%S} saved {count} trains")
            except Exception as error:
                self.stderr.write(f"{timezone.localtime():%H:%M:%S} failed: {error}")
            if options["once"]:
                break
            time.sleep(options["every"])
