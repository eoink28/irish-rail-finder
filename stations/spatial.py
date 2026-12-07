# A PostGIS function that Django does not include
import math

from django.contrib.gis.db.models import GeometryField
from django.db.models import Func


class ConvexHull(Func):
    # ST_ConvexHull draws the smallest shape that contains every point
    function = "ST_ConvexHull"
    output_field = GeometryField(srid=4326)


def bearing_degrees(from_lat, from_lng, to_lat, to_lng):
    # Compass direction from one point to another, 0 is north and 90 is east
    lat1, lat2 = math.radians(from_lat), math.radians(to_lat)
    gap = math.radians(to_lng - from_lng)
    x = math.sin(gap) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(gap)
    return round((math.degrees(math.atan2(x, y)) + 360) % 360)
