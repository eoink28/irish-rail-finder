# API URLs
from django.urls import include, path
from rest_framework.routers import DefaultRouter

from .views import (
    ConnectionViewSet,
    FavouriteViewSet,
    JourneyView,
    LiveTrainsView,
    ReachView,
    StationViewSet,
    TrackDelaysView,
)

# The router builds the list and detail URLs
router = DefaultRouter()
router.register("stations", StationViewSet, basename="station")
router.register("connections", ConnectionViewSet, basename="connection")
router.register("favourites", FavouriteViewSet, basename="favourite")

urlpatterns = [
    path("", include(router.urls)),
    path("trains/live/", LiveTrainsView.as_view(), name="live-trains"),
    path("delays/track/", TrackDelaysView.as_view(), name="track-delays"),
    path("journey/", JourneyView.as_view(), name="journey"),
    path("reach/", ReachView.as_view(), name="reach"),
]
