# Register tables in the Django admin
from django.contrib.gis import admin

from .models import Connection, Station, TrainSnapshot

# GISModelAdmin shows a small map for editing points and lines
admin.site.register(Station, admin.GISModelAdmin)
admin.site.register(Connection, admin.GISModelAdmin)
admin.site.register(TrainSnapshot, admin.GISModelAdmin)
