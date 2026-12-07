# Database tables. GeoDjango adds the geometry fields
from django.contrib.gis.db import models


class Station(models.Model):
    # A train station, stored as a point. Loaded from the Irish Rail API.
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=10, unique=True)
    # A station can be more than one type, for example DART and suburban
    is_dart = models.BooleanField(default=False)
    is_mainline = models.BooleanField(default=False)
    is_suburban = models.BooleanField(default=False)
    # GeoDjango adds a spatial index automatically
    location = models.PointField(srid=4326)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Connection(models.Model):
    # Two stations next to each other on the rail network.
    # Built from the stop lists of real trains, see build_network.
    from_station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="links_from"
    )
    to_station = models.ForeignKey(
        Station, on_delete=models.CASCADE, related_name="links_to"
    )
    # Straight line between the two stations, drawn on the map
    track = models.LineStringField(srid=4326)
    # Length in metres, measured by PostGIS
    length_m = models.FloatField()

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["from_station", "to_station"], name="unique_connection"
            )
        ]

    def __str__(self):
        return f"{self.from_station.name} to {self.to_station.name}"


class TrainSnapshot(models.Model):
    # One reading of one running train. The collector saves these every minute
    # and the delays along the track are worked out from them.
    class TrainType(models.TextChoices):
        DART = "dart", "DART"
        INTERCITY = "intercity", "Intercity"
        ENTERPRISE = "enterprise", "Enterprise"
        COMMUTER = "commuter", "Commuter"

    train_code = models.CharField(max_length=10)
    train_type = models.CharField(max_length=10, choices=TrainType.choices)
    direction = models.CharField(max_length=60, blank=True)
    # Minutes late. Negative means early
    delay_min = models.IntegerField()
    location = models.PointField(srid=4326)
    captured_at = models.DateTimeField(db_index=True)
    # The stretch of track the train was on, so delays can be shown per stretch.
    # Empty when the train was too far from every link.
    connection = models.ForeignKey(
        Connection, null=True, blank=True, on_delete=models.SET_NULL, related_name="readings"
    )

    class Meta:
        ordering = ["-captured_at"]

    def __str__(self):
        return f"{self.train_code} at {self.captured_at:%H:%M}"


class FavouriteStation(models.Model):
    # There are no user accounts. Each browser makes a random id the first
    # time it opens the app, and its favourites are saved against that id.
    device_id = models.CharField(max_length=64, db_index=True)
    station = models.ForeignKey(Station, on_delete=models.CASCADE, related_name="favourites")
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["station__name"]
        constraints = [
            models.UniqueConstraint(fields=["device_id", "station"], name="one_favourite_per_station"),
        ]

    def __str__(self):
        return self.station.name
