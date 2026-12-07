# Convert rows to GeoJSON for the API
from rest_framework import serializers
from rest_framework_gis.serializers import GeoFeatureModelSerializer

from .models import Connection, FavouriteStation, Station


class StationSerializer(GeoFeatureModelSerializer):
    class Meta:
        model = Station
        geo_field = "location"
        # Keeps id inside properties, where the map page reads it
        id_field = False
        fields = ("id", "name", "code", "is_dart", "is_mainline", "is_suburban")


class ConnectionSerializer(GeoFeatureModelSerializer):
    class Meta:
        model = Connection
        geo_field = "track"
        id_field = False
        fields = ("id", "length_m")


class FavouriteSerializer(serializers.ModelSerializer):
    # The name is sent back too, so the page can list favourites without looking it up
    station_name = serializers.CharField(source="station.name", read_only=True)

    class Meta:
        model = FavouriteStation
        fields = ("id", "station", "station_name", "note", "created_at")
