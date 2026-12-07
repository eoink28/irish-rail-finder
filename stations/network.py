# The rail network as a graph, used by the journey planner and the reach query
import networkx as nx
from django.contrib.gis.db.models.functions import ClosestPoint, Distance
from django.contrib.gis.geos import Point
from django.db.models import Q

from .models import Connection

# A direct link is a shortcut if going through a station in between is at most
# this much longer. 1.2 means 20 percent longer.
SHORTCUT_TOLERANCE = 1.2
# A train further than this from every rail link is not matched to one
SNAP_METRES = 5000


def load_graph():
    # Stations are the nodes. Each Connection is an edge weighted by its length in metres.
    graph = nx.Graph()
    for link in Connection.objects.values("from_station_id", "to_station_id", "length_m"):
        graph.add_edge(link["from_station_id"], link["to_station_id"], length=link["length_m"])
    return graph


def shortest_route(graph, start_id, end_id):
    # List of station ids from start to end, or None if there is no route
    try:
        return nx.shortest_path(graph, start_id, end_id, weight="length")
    except (nx.NetworkXNoPath, nx.NodeNotFound):
        return None


def route_length_m(graph, route):
    # Adds up the length of every link on the route
    return sum(graph[a][b]["length"] for a, b in zip(route, route[1:]))


def stations_within(graph, start_id, max_m):
    # Station ids reachable along the track within max_m metres
    if start_id not in graph:
        return {start_id: 0}
    return nx.single_source_dijkstra_path_length(graph, start_id, cutoff=max_m, weight="length")


def remove_shortcuts():
    # Some trains skip small stations, so the network can get a direct link
    # that runs over the same track as two shorter links. That draws a triangle.
    # This deletes the direct link and keeps the two shorter ones.
    graph = load_graph()
    shortcuts = []
    for first, second, link in graph.edges(data=True):
        for middle in set(graph[first]) & set(graph[second]):
            detour = graph[first][middle]["length"] + graph[middle][second]["length"]
            if detour <= link["length"] * SHORTCUT_TOLERANCE:
                shortcuts.append((first, second))
                break

    for first, second in shortcuts:
        Connection.objects.filter(
            Q(from_station_id=first, to_station_id=second)
            | Q(from_station_id=second, to_station_id=first)
        ).delete()
    return len(shortcuts)


def nearest_link(lat, lng):
    # The rail link closest to a point, with the closest point on it as snapped.
    # None if every link is more than SNAP_METRES away.
    point = Point(lng, lat, srid=4326)
    link = (
        Connection.objects.annotate(gap=Distance("track", point), snapped=ClosestPoint("track", point))
        .order_by("gap")
        .first()
    )
    if link is None or link.gap.m > SNAP_METRES:
        return None
    return link
