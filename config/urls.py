# Main URL list
from django.contrib import admin
from django.contrib.staticfiles import finders
from django.http import FileResponse, JsonResponse
from django.urls import include, path
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView

from stations.views import map_page


def manifest(request):
    # Tells the phone how to install the site as an app
    return JsonResponse(
        {
            "name": "Irish Rail Finder",
            "short_name": "Rail Finder",
            "description": "Live Irish Rail trains, delays along the track and a journey planner.",
            "start_url": "/",
            "scope": "/",
            "display": "standalone",
            "background_color": "#00563f",
            "theme_color": "#00563f",
            "icons": [
                {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
                {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"},
            ],
        },
        content_type="application/manifest+json",
    )


def service_worker(request):
    # The service worker has to be served from the top of the site so it can
    # control every page, which is why it is not just a static file
    response = FileResponse(open(finders.find("js/sw.js"), "rb"), content_type="application/javascript")
    response["Service-Worker-Allowed"] = "/"
    response["Cache-Control"] = "no-cache"
    return response


urlpatterns = [
    # Built in admin site
    path("admin/", admin.site.urls),
    # The map page and the files that make it an installable app
    path("", map_page, name="map"),
    path("manifest.webmanifest", manifest, name="manifest"),
    path("sw.js", service_worker, name="service-worker"),
    # All the API endpoints live under /api/
    path("api/", include("stations.urls")),
    # Auto generated API docs
    path("api/schema/", SpectacularAPIView.as_view(), name="schema"),
    path("api/docs/", SpectacularSwaggerView.as_view(url_name="schema"), name="docs"),
]
