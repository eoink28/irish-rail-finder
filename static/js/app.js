/*
  Irish Rail Finder, map page.
  Plain JavaScript with Leaflet. It talks to the Django API under /api/.
*/
(function () {
  "use strict";

  // Settings and shared state

  const API = "/api";
  // Train type colours, the same as the CSS variables
  const COLOURS = { dart: "#15803d", intercity: "#1d4ed8", enterprise: "#7c3aed", commuter: "#ea580c" };
  const TYPE_NAMES = { dart: "DART", intercity: "Intercity", enterprise: "Enterprise", commuter: "Commuter" };
  const RAIL_GREEN = "#00563f";
  // Red ring for trains 10 minutes or more late
  const LATE_RED = "#c8281e";
  // Rail links with no trains on them, also used for "No trains" on the delays scale
  const LINK_GREY = "#7b8a82";
  // Reach colours, from the nearest quarter of the distance (dark) to the furthest (light)
  const BAND_COLOURS = ["#00563f", "#2f8a5f", "#6bb187", "#b3dbc1"];
  const LIVE_REFRESH_MS = 10000;
  // Size of a train marker on the screen in pixels
  const TRAIN_ICON_PX = 52;
  // How many trains the timetable tab shows
  const TIMETABLE_TRAINS = 10;
  // The collector saves a reading every minute, so the delays are reloaded as often
  const DELAY_REFRESH_MS = 60000;
  // Trains closer than this on the screen are drawn as one marker
  const GROUP_PIXELS = 30;

  const state = {
    // GeoJSON features of every station, and the same stations by lower case name
    stations: [],
    byName: new Map(),
    activeTab: "live",
    // Train type picked in the live filter, empty for all trains
    liveType: "",
    // GeoJSON features of the trains from the last update
    trains: [],
    // Code of the train whose popup is open, so it stays open after a redraw
    openTrain: null,
    popupOpen: false,
    // The rail links as GeoJSON
    links: null,
    // Station picked on the timetable tab
    timetableStation: null,
    // This browser's favourite stations, from the API
    favourites: [],
  };

  // One layer group for each thing drawn on the map
  const layers = {};
  // The marker each train is drawn in, by train code, so the list can open it
  const trainMarkers = {};
  let map = null;
  let mapKey = null;
  // Reloads the live trains or the delays while their tab is open
  let refreshTimer = null;

  // Small helpers

  const $ = (id) => document.getElementById(id);

  // Stops text from the API being read as HTML
  function esc(text) {
    const div = document.createElement("div");
    div.textContent = text == null ? "" : String(text);
    return div.innerHTML;
  }

  function showStatus(message) {
    $("status").textContent = message;
  }

  // Calls the API and returns the JSON. Throws a readable error if it fails.
  async function getJson(path) {
    const response = await fetch(API + path);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || firstError(data) || "Something went wrong.");
    }
    return data;
  }

  // A random id for this browser, kept in local storage. Favourites are
  // saved against it, so they belong to this phone without needing a login.
  function deviceId() {
    if (state.deviceId) return state.deviceId;
    try {
      state.deviceId = localStorage.getItem("deviceId");
    } catch (error) {
      // Some private browsing modes block local storage
    }
    if (!state.deviceId) {
      state.deviceId = crypto.randomUUID();
      try {
        localStorage.setItem("deviceId", state.deviceId);
      } catch (error) {
        // The id then only lasts until the page is closed
      }
    }
    return state.deviceId;
  }

  // Sends a request to the favourites API with this browser's id
  async function sendJson(path, method, body) {
    const response = await fetch(API + path, {
      method: method,
      headers: { "Content-Type": "application/json", "X-Device-Id": deviceId() },
      body: body ? JSON.stringify(body) : undefined,
    });
    // A delete sends nothing back
    if (response.status === 204) return null;
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || firstError(data) || "Something went wrong.");
    }
    return data;
  }

  // Validation errors from the API look like { from_id: "message" }
  function firstError(data) {
    const values = Object.values(data);
    if (!values.length) return "";
    return String(values[0]);
  }

  // Marks one button in a group as active, such as a filter chip or a toggle
  function selectButton(groupId, chosen) {
    document.querySelectorAll("#" + groupId + " button").forEach((button) => {
      button.classList.toggle("active", button === chosen);
    });
  }

  // A time like 17:05, with the day added when it is not today
  function clockTime(date) {
    const options = { hour: "2-digit", minute: "2-digit" };
    if (date.toDateString() !== new Date().toDateString()) {
      options.weekday = "short";
    }
    return date.toLocaleString("en-IE", options);
  }

  function plural(count, word) {
    if (count === 1) return count + " " + word;
    return count + " " + word + "s";
  }

  // Words and a colour class for a delay in minutes
  function delayText(minutes) {
    if (minutes > 0) return minutes + " min late";
    if (minutes < 0) return -minutes + " min early";
    return "On time";
  }

  function delayClass(minutes) {
    if (minutes >= 5) return "late";
    if (minutes > 0) return "slight";
    return "good";
  }

  function delayLabel(minutes) {
    return '<span class="delay ' + delayClass(minutes) + '">' + delayText(minutes) + "</span>";
  }

  // Delay colours for the delays tab, from early (green) to very late (red)
  function delayColour(minutes) {
    if (minutes < 0) return "#22c55e";
    if (minutes < 2) return "#a3e635";
    if (minutes < 5) return "#facc15";
    if (minutes < 10) return "#fb923c";
    return "#ef4444";
  }

  // Map setup

  function setUpMap() {
    // Fits the whole island in the map, whatever the screen size
    map = L.map("map", { zoomControl: true }).fitBounds([[51.4, -10.5], [55.4, -5.9]]);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18,
      attribution: '&copy; OpenStreetMap contributors, train data from <a href="https://www.irishrail.ie" target="_blank" rel="noopener">Irish Rail</a>',
    }).addTo(map);
    addMapKey();

    // Order matters. Later layers sit on top of earlier ones.
    ["links", "heat", "reach", "route", "stations", "trains"].forEach((name) => {
      layers[name] = L.layerGroup().addTo(map);
    });

    // Stations get their own pane above every line, so a line drawn later
    // never covers them. Train markers sit higher again.
    map.createPane("stations");
    map.getPane("stations").style.zIndex = 450;
  }

  // Station dots get a little bigger as the map zooms in. They stay smaller
  // than the train markers so the trains always stand out.
  function stationRadius() {
    const zoom = map.getZoom();
    if (zoom <= 7) return 3;
    if (zoom <= 9) return 4;
    if (zoom <= 11) return 5;
    return 6;
  }

  function resizeStations() {
    const radius = stationRadius();
    layers.stations.eachLayer((marker) => marker.setRadius(radius));
  }

  // The key in the corner of the map, so the panel is left for the trains
  function addMapKey() {
    const key = L.control({ position: "bottomleft" });
    key.onAdd = () => {
      mapKey = L.DomUtil.create("div", "map-key");
      mapKey.innerHTML =
        '<span><svg viewBox="0 0 40 40" width="24" height="24"><polygon points="20,1 29,15 11,15" fill="#52606d"/>' +
        '<circle cx="20" cy="20" r="8" fill="#52606d" stroke="#fff" stroke-width="2"/></svg>Direction</span>' +
        '<span><svg viewBox="0 0 40 40" width="24" height="24"><circle cx="20" cy="20" r="9" fill="#52606d" ' +
        'stroke="' + LATE_RED + '" stroke-width="4"/></svg>10+ min late</span>' +
        '<span><svg viewBox="0 0 40 40" width="24" height="24"><circle cx="20" cy="20" r="12" fill="' + RAIL_GREEN + '" ' +
        'stroke="#fff" stroke-width="2"/><text x="20" y="25" text-anchor="middle" font-size="14" font-weight="700" ' +
        'fill="#fff">2</text></svg>Trains close together</span>';
      return mapKey;
    };
    key.addTo(map);
  }

  // The key only explains the train markers, so it shows on the live tab.
  // It is hidden while a popup is open, so it never covers the popup.
  function updateMapKey() {
    mapKey.hidden = state.activeTab !== "live" || state.popupOpen;
  }

  // Stations and the rail links

  async function loadStations() {
    const data = await getJson("/stations/");
    state.stations = data.features;

    const list = $("station-names");
    state.stations.forEach((feature) => {
      const properties = feature.properties;
      state.byName.set(properties.name.toLowerCase(), feature);

      const option = document.createElement("option");
      option.value = properties.name;
      list.appendChild(option);

      const [lng, lat] = feature.geometry.coordinates;
      const marker = L.circleMarker([lat, lng], {
        pane: "stations",
        radius: stationRadius(),
        weight: 2,
        color: "#1f2933",
        fillColor: properties.is_dart ? COLOURS.dart : "#ffffff",
        fillOpacity: 1,
      });
      marker.bindPopup(() => stationPopup(feature), { minWidth: 260, maxWidth: 300 });
      marker.on("popupopen", (event) => {
        // Clicking a station also picks it on the timetable tab
        state.timetableStation = feature;
        $("timetable-station").value = properties.name;
        if (state.activeTab === "timetable") loadTimetable();
        loadPhoto(feature, event.popup);
        loadBoard(feature, event.popup);
      });
      marker.addTo(layers.stations);
    });
  }

  async function loadLinks() {
    const data = await getJson("/connections/");
    // Kept for the delays tab, which colours every stretch
    state.links = data;
    L.geoJSON(data, { style: { color: LINK_GREY, weight: 2.5, opacity: 0.9 } }).addTo(layers.links);
  }

  function findStation(name) {
    return state.byName.get(name.trim().toLowerCase()) || null;
  }

  // Station popup with a photo and the next trains

  function stationPopup(feature) {
    const properties = feature.properties;
    const name = esc(properties.name);
    return (
      '<div class="station-card">' +
      '<div class="station-photo" id="photo-' + properties.id + '" hidden></div>' +
      '<div class="station-body">' +
      "<h3>" + name + "</h3>" +
      '<div class="board" id="board-' + properties.id + '"><p class="board-empty">Loading the next trains...</p></div>' +
      '<div class="actions">' +
      '<button type="button" data-action="from" data-name="' + name + '">From here</button>' +
      '<button type="button" data-action="to" data-name="' + name + '">To here</button>' +
      '<button type="button" data-action="reach" data-name="' + name + '">Reach</button>' +
      '<button type="button" data-action="favourite" data-id="' + properties.id + '">' +
      (favouriteFor(properties.id) ? "Saved" : "Save") + "</button>" +
      "</div></div></div>"
    );
  }

  // The photo and the board load after the popup opens and make it taller.
  // Popups grow upwards, so this moves the map down until the top is in view.
  function keepInView(popup) {
    const top = popup.getElement().getBoundingClientRect().top;
    const mapTop = map.getContainer().getBoundingClientRect().top;
    const hidden = mapTop + 10 - top;
    if (hidden > 0) map.panBy([0, -hidden]);
  }

  // Puts a Wikipedia photo of the station at the top of the popup. If there is
  // no photo, or Wikipedia does not answer, the space stays hidden.
  async function loadPhoto(feature, popup) {
    const id = feature.properties.id;
    let data;
    try {
      data = await getJson("/stations/" + id + "/photo/");
    } catch (error) {
      return;
    }
    const box = $("photo-" + id);
    if (!box || !data.photo) return;

    const image = document.createElement("img");
    image.src = data.photo.image;
    image.alt = data.photo.title;
    image.addEventListener("load", () => keepInView(popup));

    const credit = document.createElement("a");
    credit.href = data.photo.page;
    credit.target = "_blank";
    credit.rel = "noopener";
    credit.textContent = "Photo: Wikipedia";

    box.append(image, credit);
    box.hidden = false;
  }

  // Codes of the trains running right now. Empty if the live trains can't load.
  async function runningTrainCodes() {
    try {
      const live = await getJson("/trains/live/");
      return new Set(live.features.map((train) => train.properties.code));
    } catch (error) {
      return new Set();
    }
  }

  // One line of the station timetable. A train that is already running can be
  // clicked to find it on the map.
  function boardRow(train, running) {
    let due = train.due_min + " min";
    if (train.due_min <= 0) due = "Due";

    let late = "";
    if (train.late_min > 0) late = '<span class="board-late">+' + train.late_min + "</span>";

    const onMap = running.has(train.code);
    let tag = "";
    if (onMap) tag = '<span class="map-tag">On map</span>';

    const cells =
      '<td class="due">' + due + "</td>" +
      '<td><span class="to">' + esc(train.destination) + "</span>" +
      '<span class="from">from ' + esc(train.origin) + "</span>" + tag + "</td>" +
      '<td class="time">' + esc(train.arrives) + late + "</td>";

    if (onMap) {
      return '<tr class="on-map" data-train="' + esc(train.code) + '" title="Show this train on the map">' + cells + "</tr>";
    }
    return "<tr>" + cells + "</tr>";
  }

  function boardHtml(trains, running) {
    if (!trains.length) {
      return '<p class="board-empty">No trains in the next 90 minutes</p>';
    }
    const rows = trains.map((train) => boardRow(train, running)).join("");
    return '<table class="timetable"><tr><th>Due</th><th>Train</th><th>Time</th></tr>' + rows + "</table>";
  }

  // Fills the board in the station popup with the next 4 trains
  async function loadBoard(feature, popup) {
    const id = feature.properties.id;
    let html;
    try {
      const data = await getJson("/stations/" + id + "/board/");
      const running = await runningTrainCodes();
      html = boardHtml(data.trains, running);
    } catch (error) {
      html = '<p class="board-empty">Live times are not available</p>';
    }

    // The popup may have been closed while the times were loading
    const board = $("board-" + id);
    if (!board) return;
    board.innerHTML = html;
    keepInView(popup);
  }

  // Shows a train from a station board on the live map and opens its popup
  async function showTrainOnMap(code) {
    map.closePopup();
    // A type filter could hide the train, so the live tab goes back to all trains
    state.liveType = "";
    selectButton("live-filter", document.querySelector('#live-filter [data-type=""]'));
    if (state.activeTab !== "live") openTab("live");
    await loadLiveTrains();
    focusTrain(code);
  }

  // Buttons inside popups. The popup HTML is created fresh each time, so one
  // listener on the document handles all of them.
  function handlePopupButtons(event) {
    const row = event.target.closest("[data-train]");
    if (row) {
      showTrainOnMap(row.dataset.train);
      return;
    }
    const button = event.target.closest("[data-action]");
    if (!button) return;
    // Saving keeps the popup open, so the button can change to Saved
    if (button.dataset.action === "favourite") {
      toggleFavourite(Number(button.dataset.id), button);
      return;
    }
    const name = button.dataset.name;
    if (button.dataset.action === "from") {
      $("journey-from").value = name;
      openTab("journey");
    } else if (button.dataset.action === "to") {
      $("journey-to").value = name;
      openTab("journey");
    } else if (button.dataset.action === "reach") {
      $("reach-station").value = name;
      openTab("reach");
    }
    map.closePopup();
  }

  // Tabs

  function openTab(name) {
    state.activeTab = name;
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.classList.toggle("active", tab.dataset.pane === name);
    });
    document.querySelectorAll(".pane").forEach((pane) => {
      pane.hidden = pane.id !== "pane-" + name;
    });
    updateMapKey();

    // Each tab shows only its own layers
    layers.trains.clearLayers();
    layers.heat.clearLayers();
    layers.route.clearLayers();
    layers.reach.clearLayers();

    startRefreshing();
  }

  // Loads the open tab's data now, then again every so often. Only the live,
  // timetable and delays tabs change on their own.
  function startRefreshing() {
    clearInterval(refreshTimer);
    if (state.activeTab === "live") {
      loadLiveTrains();
      refreshTimer = setInterval(loadLiveTrains, LIVE_REFRESH_MS);
    } else if (state.activeTab === "delays") {
      loadDelays();
      refreshTimer = setInterval(loadDelays, DELAY_REFRESH_MS);
    } else if (state.activeTab === "timetable") {
      loadTimetable();
      refreshTimer = setInterval(loadTimetable, LIVE_REFRESH_MS);
    }
  }

  // Live trains

  // The circle of a train marker. Trains 10 or more minutes late get a thick red ring.
  function circle(radius, colour, late) {
    let ring = "#ffffff";
    let width = 2;
    if (late) {
      ring = LATE_RED;
      width = 4;
    }
    return '<circle cx="20" cy="20" r="' + radius + '" fill="' + colour + '" stroke="' + ring + '" stroke-width="' + width + '"/>';
  }

  // The train icons are drawn on a 40 by 40 grid and shown bigger than that,
  // so they stand out from the station dots
  function markerIcon(svg) {
    const half = TRAIN_ICON_PX / 2;
    return L.divIcon({ className: "train-icon", html: svg, iconSize: [TRAIN_ICON_PX, TRAIN_ICON_PX], iconAnchor: [half, half] });
  }

  // A circle with an arrow on the front. The icon is turned to face the way
  // the train is heading. Trains with no known heading get a plain circle.
  function trainIcon(properties) {
    const colour = COLOURS[properties.type];
    const dot = circle(8, colour, properties.delay_min >= 10);
    if (properties.bearing === null) {
      return markerIcon('<svg width="' + TRAIN_ICON_PX + '" height="' + TRAIN_ICON_PX + '" viewBox="0 0 40 40">' + dot + "</svg>");
    }
    const arrow = '<polygon points="20,1 29,15 11,15" fill="' + colour + '" stroke="#ffffff" stroke-width="1.5"/>';
    return markerIcon(
      '<svg width="' + TRAIN_ICON_PX + '" height="' + TRAIN_ICON_PX + '" viewBox="0 0 40 40" style="transform:rotate(' + properties.bearing + 'deg)">' +
      arrow + dot + "</svg>"
    );
  }

  // Trains that sit on top of each other would show arrows pointing both ways.
  // They get one circle with a count instead, in their type colour if they all
  // share one, otherwise in the brand green.
  function groupIcon(trains) {
    const firstType = trains[0].properties.type;
    const sameType = trains.every((train) => train.properties.type === firstType);
    const colour = sameType ? COLOURS[firstType] : RAIL_GREEN;
    const late = trains.some((train) => train.properties.delay_min >= 10);
    return markerIcon(
      '<svg width="' + TRAIN_ICON_PX + '" height="' + TRAIN_ICON_PX + '" viewBox="0 0 40 40">' + circle(12, colour, late) +
      '<text x="20" y="25" text-anchor="middle" font-size="14" font-weight="700" fill="#ffffff">' + trains.length + "</text></svg>"
    );
  }

  function trainCard(properties) {
    let route = esc(properties.code);
    if (properties.origin) {
      route = esc(properties.start_time + " " + properties.origin + " to " + properties.destination);
    }
    let nextStop = "";
    if (properties.next_stop) {
      nextStop = "<dt>Next stop</dt><dd>" + esc(properties.next_stop) + "</dd>";
    }
    return (
      '<div class="train-card">' +
      '<div class="head"><span class="type-tag ' + properties.type + '">' + TYPE_NAMES[properties.type] + "</span>" +
      '<span class="code">' + esc(properties.code) + "</span>" + delayLabel(properties.delay_min) + "</div>" +
      '<div class="route">' + route + "</div>" +
      "<dl><dt>Now</dt><dd>" + esc(properties.status) + "</dd>" + nextStop + "</dl>" +
      "</div>"
    );
  }

  // Puts trains that would overlap on the screen into one group. How close
  // they look depends on the zoom, so this runs again after every zoom.
  function groupOnScreen(features) {
    const groups = [];
    features.forEach((feature) => {
      const [lng, lat] = feature.geometry.coordinates;
      const spot = map.latLngToLayerPoint([lat, lng]);
      const near = groups.find((group) => group.spot.distanceTo(spot) < GROUP_PIXELS);
      if (near) {
        near.trains.push(feature);
      } else {
        groups.push({ spot: spot, trains: [feature] });
      }
    });
    return groups.map((group) => group.trains);
  }

  function drawTrains(features) {
    const reopen = state.openTrain;
    layers.trains.clearLayers();
    groupOnScreen(features).forEach((trains) => {
      const [lng, lat] = trains[0].geometry.coordinates;
      let icon = groupIcon(trains);
      if (trains.length === 1) icon = trainIcon(trains[0].properties);

      const cards = trains.map((train) => trainCard(train.properties)).join("");
      const marker = L.marker([lat, lng], { icon: icon })
        .bindPopup(cards, { minWidth: 250, maxWidth: 300, maxHeight: 340 })
        .on("popupopen", () => {
          state.openTrain = trains[0].properties.code;
        })
        .on("popupclose", () => {
          state.openTrain = null;
        })
        .addTo(layers.trains);
      trains.forEach((train) => {
        trainMarkers[train.properties.code] = marker;
      });
    });

    // Opens the same train again if its popup was open before the redraw
    if (reopen && trainMarkers[reopen]) {
      trainMarkers[reopen].openPopup();
    }
  }

  // One line of the train list, read like a timetable: start time, route, delay
  function trainRow(feature) {
    const properties = feature.properties;
    let route = properties.code;
    if (properties.origin) route = properties.origin + " to " + properties.destination;
    let where = properties.status;
    if (properties.next_stop) where = "Next stop " + properties.next_stop;
    return (
      '<li><button type="button" class="train-row ' + properties.type + '" data-code="' + esc(properties.code) + '">' +
      '<span class="time">' + esc(properties.start_time) + "</span>" +
      '<span class="route">' + esc(route) + "</span>" + delayLabel(properties.delay_min) +
      '<span class="where"><b>' + esc(properties.code) + "</b>" + esc(where) + "</span>" +
      "</button></li>"
    );
  }

  function mostLateFirst(a, b) {
    return b.properties.delay_min - a.properties.delay_min;
  }

  // The list in the panel, most late first
  function listTrains(features) {
    const sorted = [...features].sort(mostLateFirst);
    $("train-list").innerHTML = sorted.map(trainRow).join("");

    if (features.length) {
      $("live-summary").textContent = "Most delayed first";
    } else {
      $("live-summary").textContent = "No trains running right now";
    }
  }

  // The bar at the top of the panel, split into on time, slightly late and late
  function showPunctuality(features) {
    const counts = { good: 0, slight: 0, late: 0 };
    features.forEach((feature) => {
      counts[delayClass(feature.properties.delay_min)] += 1;
    });
    $("stat-running").textContent = features.length;
    for (const name of Object.keys(counts)) {
      $("stat-" + name).textContent = counts[name];
      // Each part of the bar is as wide as its share of the trains
      let share = 0;
      if (features.length) share = (counts[name] / features.length) * 100;
      document.querySelector("#punctuality ." + name).style.width = share + "%";
    }
  }

  async function loadLiveTrains() {
    try {
      let query = "";
      if (state.liveType) query = "?type=" + state.liveType;
      const data = await getJson("/trains/live/" + query);

      // A tab change can happen while the request is running
      if (state.activeTab !== "live") return;
      state.trains = data.features;
      drawTrains(state.trains);
      listTrains(state.trains);
      showPunctuality(state.trains);
      if (data.stale) {
        showStatus("Irish Rail is slow, showing the last update");
      } else {
        showStatus("Updated " + clockTime(new Date()));
      }
    } catch (error) {
      $("live-summary").textContent = "Could not load trains.";
      showStatus(navigator.onLine ? "Irish Rail is not responding" : "You are offline");
    }
  }

  // Moves the map to one train and opens its popup. Used by the list and the station boards.
  function focusTrain(code) {
    const train = state.trains.find((feature) => feature.properties.code === code);
    if (!train) return;
    const [lng, lat] = train.geometry.coordinates;
    // No animation, so the trains are redrawn for the new zoom before the popup opens
    map.setView([lat, lng], Math.max(map.getZoom(), 11), { animate: false });
    trainMarkers[code].openPopup();
  }

  // Clicking a train in the list moves the map to it and opens its popup
  function handleTrainList(event) {
    const row = event.target.closest(".train-row");
    if (row) focusTrain(row.dataset.code);
  }

  // Delays

  function delayQuery() {
    return "?hours=" + $("heat-hours").value + "&type=" + $("heat-type").value;
  }

  function averageText(properties) {
    return delayText(Math.round(properties.average_delay)) + " on average, " + properties.readings + " readings";
  }

  // Says how many readings the map is built from and how far back they go.
  // If the collector has not run for the whole window, longer windows look the same.
  function showReadingSpan(data) {
    const note = $("delay-span");
    if (!data.readings) {
      note.textContent = "";
      return;
    }
    const count = data.readings.toLocaleString("en-IE");
    const since = new Date(data.since);
    const windowStart = Date.now() - data.hours * 3600 * 1000;
    // Ten minutes of slack, since the first reading is never exactly at the window start
    if (since.getTime() - windowStart > 10 * 60 * 1000) {
      note.textContent = count + " readings. They only go back to " + clockTime(since) + ", so a longer window looks the same for now.";
    } else {
      note.textContent = count + " readings since " + clockTime(since) + ".";
    }
  }

  // Every stretch of track between two stations, coloured by its average delay.
  // Returns the stretches for the worst list.
  function drawStretches(data) {
    // Stretches with no readings had no trains held up, so they are drawn as on time
    L.geoJSON(state.links, {
      style: { color: delayColour(0), weight: 7, opacity: 0.95, lineCap: "round" },
    }).addTo(layers.heat);

    return data.features.map((feature) => {
      const properties = feature.properties;
      const line = L.geoJSON(feature, {
        style: { color: delayColour(properties.average_delay), weight: 7, opacity: 0.95, lineCap: "round" },
      })
        .bindTooltip(properties.name + "<br>" + averageText(properties))
        .addTo(layers.heat);
      return { name: properties.name, delay: properties.average_delay, bounds: line.getBounds() };
    });
  }

  // The six worst stretches. Each button keeps the bounds to zoom to.
  function listWorst(items, title) {
    if (!items.length) {
      $("heat-summary").textContent = "No readings in this window yet. The collector saves one each minute.";
      $("heat-list").innerHTML = "";
      return;
    }
    $("heat-summary").textContent = title;
    const worst = [...items].sort((a, b) => b.delay - a.delay).slice(0, 6);
    $("heat-list").innerHTML = worst
      .map((item) => {
        return (
          '<li><button type="button" data-bounds="' + item.bounds.toBBoxString() + '">' + esc(item.name) + "</button>" +
          delayLabel(Math.round(item.delay)) + "</li>"
        );
      })
      .join("");
  }

  async function loadDelays() {
    $("heat-summary").textContent = "Loading...";
    try {
      const data = await getJson("/delays/track/" + delayQuery());

      // A tab change can happen while the request is running
      if (state.activeTab !== "delays") return;
      layers.heat.clearLayers();
      showReadingSpan(data);
      listWorst(drawStretches(data), "Worst stretches");
    } catch (error) {
      $("heat-summary").textContent = "Could not load the delays.";
    }
  }

  // Zooms to a stretch picked from the worst list
  function zoomToWorst(event) {
    const button = event.target.closest("button");
    if (!button) return;
    const [west, south, east, north] = button.dataset.bounds.split(",").map(Number);
    map.fitBounds([[south, west], [north, east]], { padding: [60, 60], maxZoom: 12 });
  }

  // Journey planner

  // A journey time like 45 min or 2 h 10 min
  function hoursAndMinutes(minutes) {
    const hours = Math.floor(minutes / 60);
    if (hours === 0) return minutes + " min";
    return hours + " h " + (minutes % 60) + " min";
  }

  async function planJourney() {
    const result = $("journey-result");
    const start = findStation($("journey-from").value);
    const end = findStation($("journey-to").value);
    if (!start || !end) {
      result.innerHTML = '<span class="error">Pick two stations from the list.</span>';
      return;
    }

    result.textContent = "Planning...";
    try {
      const query = "?from_id=" + start.properties.id + "&to_id=" + end.properties.id;
      const data = await getJson("/journey/" + query);

      layers.route.clearLayers();
      const line = L.geoJSON(data.route, { style: { color: RAIL_GREEN, weight: 6, opacity: 0.9 } }).addTo(layers.route);
      map.fitBounds(line.getBounds(), { padding: [30, 30], maxZoom: 11 });

      // Each stop with a rough time from the start, like a timetable
      const stops = data.timetable
        .map((stop) => "<li><span>" + esc(stop.name) + '</span><span class="at">+' + stop.minutes + " min</span></li>")
        .join("");
      result.innerHTML =
        '<div class="big">About ' + hoursAndMinutes(data.minutes) + "</div>" +
        '<p class="note">' + data.distance_km + " km and " + data.stops.length + " stations. Time is based on " +
        "an average speed of 70 km/h.</p>" +
        '<ol class="line-diagram">' + stops + "</ol>";
    } catch (error) {
      result.innerHTML = '<span class="error">' + esc(error.message) + "</span>";
    }
  }

  // Reachable area

  // The colour for a station, by which quarter of the chosen distance it is in
  function bandColour(distanceKm, maxKm) {
    const band = Math.min(3, Math.floor((distanceKm / maxKm) * 4));
    return BAND_COLOURS[band];
  }

  // The shape around the stations in reach, and the stations coloured by distance
  function drawReach(data, km) {
    if (data.shape) {
      L.geoJSON(data.shape, {
        style: { color: RAIL_GREEN, weight: 2, dashArray: "6 6", fillColor: RAIL_GREEN, fillOpacity: 0.08 },
      }).addTo(layers.reach);
    }
    const stations = L.geoJSON(data.stations, {
      pointToLayer: (feature, latlng) =>
        L.circleMarker(latlng, {
          radius: 7,
          weight: 2,
          color: "#ffffff",
          fillColor: bandColour(feature.properties.distance_km, km),
          fillOpacity: 1,
        }),
      onEachFeature: (feature, layer) =>
        layer.bindTooltip(feature.properties.name + ", " + feature.properties.distance_km + " km"),
    }).addTo(layers.reach);
    map.fitBounds(stations.getBounds(), { padding: [30, 30] });
  }

  // A timetable of every station in reach, nearest first. The start station is left out.
  function reachTable(data, startId, km) {
    const others = data.stations.features
      .filter((feature) => feature.properties.id !== startId)
      .sort((a, b) => a.properties.distance_km - b.properties.distance_km);

    const title = '<p class="reach-title">' + plural(others.length, "station") + " within " + km + " km of " + esc(data.station) + "</p>";
    if (!others.length) return title;

    let rows = "";
    for (const feature of others) {
      const properties = feature.properties;
      const [lng, lat] = feature.geometry.coordinates;
      rows +=
        '<tr data-lat="' + lat + '" data-lng="' + lng + '">' +
        '<td><i style="background:' + bandColour(properties.distance_km, km) + '"></i>' + esc(properties.name) + "</td>" +
        "<td>" + Math.round(properties.distance_km) + " km</td>" +
        "<td>" + properties.minutes + " min</td></tr>";
    }
    return (
      title +
      '<table class="reach-table"><thead><tr><th>Station</th><th>Distance</th><th>Time</th></tr></thead>' +
      "<tbody>" + rows + "</tbody></table>"
    );
  }

  async function showReach() {
    const result = $("reach-result");
    const start = findStation($("reach-station").value);
    if (!start) {
      result.innerHTML = '<span class="error">Pick a station from the list.</span>';
      return;
    }

    result.textContent = "Working...";
    try {
      const km = Number($("reach-km").value);
      const data = await getJson("/reach/?station_id=" + start.properties.id + "&km=" + km);
      layers.reach.clearLayers();
      drawReach(data, km);
      result.innerHTML = reachTable(data, start.properties.id, km);
    } catch (error) {
      result.innerHTML = '<span class="error">' + esc(error.message) + "</span>";
    }
  }

  // Zooms to a station picked from the reach timetable
  function zoomToReachRow(event) {
    const row = event.target.closest("tr[data-lat]");
    if (row) map.setView([Number(row.dataset.lat), Number(row.dataset.lng)], 12);
  }

  // Timetable tab

  // The next trains at one station, on a board like the ones on platforms.
  // Trains already running can be clicked to find them on the map.
  async function showTimetable() {
    const result = $("timetable-result");
    const station = findStation($("timetable-station").value);
    if (!station) {
      result.innerHTML = '<span class="error">Pick a station from the list.</span>';
      return;
    }
    state.timetableStation = station;

    const [lng, lat] = station.geometry.coordinates;
    map.setView([lat, lng], 12);
    await loadTimetable();
  }

  async function loadTimetable() {
    const station = state.timetableStation;
    if (!station) return;
    let board;
    try {
      const data = await getJson("/stations/" + station.properties.id + "/board/?count=" + TIMETABLE_TRAINS);
      const running = await runningTrainCodes();
      board = boardHtml(data.trains, running);
    } catch (error) {
      board = '<p class="board-empty">Live times are not available</p>';
    }
    $("timetable-result").innerHTML =
      '<p class="timetable-title">Next trains at ' + esc(station.properties.name) + "</p>" +
      '<div class="board">' + board + "</div>";
  }

  // Favourite stations: create, read, update and delete through the API

  async function loadFavourites() {
    try {
      state.favourites = await sendJson("/favourites/", "GET");
    } catch (error) {
      state.favourites = [];
    }
    listFavourites();
  }

  function favouriteFor(stationId) {
    return state.favourites.find((favourite) => favourite.station === stationId) || null;
  }

  function favouriteRow(favourite) {
    let note = '<span class="muted">No note</span>';
    if (favourite.note) note = esc(favourite.note);
    return (
      '<li data-favourite="' + favourite.id + '">' +
      '<button type="button" class="fav-name" data-fav-action="open">' + esc(favourite.station_name) + "</button>" +
      '<span class="fav-note">' + note + "</span>" +
      '<span class="fav-buttons">' +
      '<button type="button" data-fav-action="edit">Edit note</button>' +
      '<button type="button" data-fav-action="remove">Remove</button>' +
      "</span></li>"
    );
  }

  function listFavourites() {
    if (!state.favourites.length) {
      $("favourite-list").innerHTML = '<li class="empty">Open a station on the map and tap Save to keep it here.</li>';
      return;
    }
    $("favourite-list").innerHTML = state.favourites.map(favouriteRow).join("");
  }

  // The Save button in a station popup adds or removes that station
  async function toggleFavourite(stationId, button) {
    const existing = favouriteFor(stationId);
    try {
      if (existing) {
        await sendJson("/favourites/" + existing.id + "/", "DELETE");
      } else {
        await sendJson("/favourites/", "POST", { station: stationId, note: "" });
      }
      await loadFavourites();
      button.textContent = favouriteFor(stationId) ? "Saved" : "Save";
    } catch (error) {
      showStatus(error.message);
    }
  }

  // Turns the note into a text box, and the Edit button into a Save button
  function startEditingNote(row, favourite, button) {
    const box = document.createElement("input");
    box.type = "text";
    box.maxLength = 200;
    box.value = favourite.note;
    box.placeholder = "For example, home or work";
    row.querySelector(".fav-note").replaceChildren(box);
    button.textContent = "Save note";
    button.dataset.favAction = "save";
    box.focus();
  }

  // Clicks in the favourites list: open the timetable, edit the note or remove
  async function handleFavourites(event) {
    const button = event.target.closest("[data-fav-action]");
    if (!button) return;
    const row = button.closest("[data-favourite]");
    const favourite = state.favourites.find((item) => item.id === Number(row.dataset.favourite));
    const action = button.dataset.favAction;
    try {
      if (action === "open") {
        $("timetable-station").value = favourite.station_name;
        showTimetable();
      } else if (action === "edit") {
        startEditingNote(row, favourite, button);
      } else if (action === "save") {
        const note = row.querySelector("input").value;
        await sendJson("/favourites/" + favourite.id + "/", "PATCH", { note: note });
        await loadFavourites();
      } else if (action === "remove") {
        await sendJson("/favourites/" + favourite.id + "/", "DELETE");
        await loadFavourites();
      }
    } catch (error) {
      showStatus(error.message);
    }
  }

  // Installing the app and working offline

  function setUpInstall() {
    let promptEvent = null;
    // Opened from the home screen already, so there is nothing to install
    const installed = window.matchMedia("(display-mode: standalone)").matches || navigator.standalone === true;
    $("install-btn").hidden = installed;

    window.addEventListener("beforeinstallprompt", (event) => {
      event.preventDefault();
      promptEvent = event;
    });
    // Chrome can show its own install prompt. Other browsers, such as
    // Safari on an iPhone, get the steps to do it by hand.
    $("install-btn").addEventListener("click", async () => {
      if (promptEvent) {
        promptEvent.prompt();
        await promptEvent.userChoice;
        promptEvent = null;
      } else {
        openTab("install");
      }
    });
    window.addEventListener("appinstalled", () => {
      $("install-btn").hidden = true;
    });

    // The service worker caches the page, the stations and the map tiles
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }
  }

  // Start

  function chooseLiveType(event) {
    const chip = event.target.closest(".chip");
    if (!chip) return;
    selectButton("live-filter", chip);
    state.liveType = chip.dataset.type;
    loadLiveTrains();
  }

  function setUpEvents() {
    document.querySelectorAll(".tab").forEach((tab) => {
      tab.addEventListener("click", () => openTab(tab.dataset.pane));
    });

    $("live-filter").addEventListener("click", chooseLiveType);
    $("train-list").addEventListener("click", handleTrainList);
    $("heat-hours").addEventListener("change", loadDelays);
    $("heat-type").addEventListener("change", loadDelays);
    $("heat-list").addEventListener("click", zoomToWorst);
    $("timetable-go").addEventListener("click", showTimetable);
    $("favourite-list").addEventListener("click", handleFavourites);
    $("about-btn").addEventListener("click", () => openTab("about"));
    $("journey-go").addEventListener("click", planJourney);
    $("reach-go").addEventListener("click", showReach);
    $("reach-result").addEventListener("click", zoomToReachRow);
    $("reach-km").addEventListener("input", (event) => {
      $("reach-km-value").textContent = event.target.value + " km";
    });
    document.addEventListener("click", handlePopupButtons);

    // Groups change with the zoom, so the trains are drawn again, and the
    // station dots change size
    map.on("zoomend", () => {
      resizeStations();
      if (state.activeTab === "live") drawTrains(state.trains);
    });
    map.on("popupopen", () => {
      state.popupOpen = true;
      updateMapKey();
    });
    map.on("popupclose", () => {
      state.popupOpen = false;
      updateMapKey();
    });

    // Pause the updates while the page is hidden
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearInterval(refreshTimer);
      } else {
        startRefreshing();
      }
    });
    window.addEventListener("offline", () => showStatus("You are offline"));
  }

  async function start() {
    setUpMap();
    setUpEvents();
    setUpInstall();
    try {
      await Promise.all([loadStations(), loadLinks(), loadFavourites()]);
    } catch (error) {
      showStatus("Could not load the stations.");
    }
    openTab("live");
  }

  start();
})();
