(function () {
  const el = document.getElementById("map");
  if (!el || typeof maplibregl === "undefined") return;

  const map = new maplibregl.Map({
    container: el,
    style: "https://tiles.openfreemap.org/styles/positron",
    center: [90.4, 23.8],
    zoom: 7
  });
  map.addControl(new maplibregl.NavigationControl(), "top-right");
  const colors = ["#0b6e4f", "#d1495b", "#2e86ab", "#edae49", "#7b2cbf", "#f77f00", "#4361ee", "#6a994e"];

  map.on("load", function () {
    fetch(el.dataset.url, {credentials: "same-origin"})
      .then(response => {
        if (!response.ok) throw new Error("Map data request failed: " + response.status);
        return response.json();
      })
      .then(data => {
        const users = {}, routes = {}, all = [];
        data.points.forEach(point => {
          if (!(point.u in users)) {
            users[point.u] = {
              name: point.name,
              color: colors[Object.keys(users).length % colors.length]
            };
          }
          const position = [point.lng, point.lat];
          (routes[point.u + "|" + point.day] = routes[point.u + "|" + point.day] || []).push(position);

          const popup = document.createElement("div");
          const link = document.createElement("a");
          link.href = "/visits/" + encodeURIComponent(point.id) + "/";
          link.textContent = point.client;
          popup.appendChild(link);
          const info = document.createElement("div");
          info.textContent = point.name + " - " + point.t +
            (point.open ? " " + el.dataset.openLabel : "") +
            (point.far ? " - " + el.dataset.farLabel : "");
          popup.appendChild(info);
          new maplibregl.Marker({color: users[point.u].color})
            .setLngLat(position)
            .setPopup(new maplibregl.Popup().setDOMContent(popup))
            .addTo(map);
          all.push(position);
        });

        (data.attendance_points || []).forEach(point => {
          const position = [point.lng, point.lat];
          const popup = document.createElement("div");
          popup.textContent = el.dataset.attendanceLabel + ": " + point.name + " - " + point.t;
          new maplibregl.Marker({color: "#111827"})
            .setLngLat(position)
            .setPopup(new maplibregl.Popup().setDOMContent(popup))
            .addTo(map);
          all.push(position);
        });

        Object.keys(routes).forEach((key, index) => {
          const route = routes[key];
          if (route.length < 2) return;
          const sourceId = "visit-route-" + index;
          map.addSource(sourceId, {
            type: "geojson",
            data: {
              type: "Feature",
              properties: {},
              geometry: {type: "LineString", coordinates: route}
            }
          });
          map.addLayer({
            id: sourceId,
            type: "line",
            source: sourceId,
            paint: {
              "line-color": users[key.split("|")[0]].color,
              "line-width": 2,
              "line-dasharray": [2, 2]
            }
          });
        });

        if (all.length) {
          const bounds = new maplibregl.LngLatBounds();
          all.forEach(position => bounds.extend(position));
          map.fitBounds(bounds, {padding: 30, maxZoom: 14});
        }

        const legend = document.getElementById("legend");
        legend.textContent = data.points.length
          ? data.points.length + " " + el.dataset.visitsLabel + ": "
          : el.dataset.noVisitsLabel;
        Object.values(users).forEach(user => {
          const item = document.createElement("span");
          item.textContent = user.name + "  ";
          item.style.color = user.color;
          item.style.fontWeight = "600";
          legend.appendChild(item);
        });
        if (data.attendance_points && data.attendance_points.length) {
          const item = document.createElement("span");
          item.textContent = " ● " + el.dataset.attendanceCheckinsLabel +
            " (" + data.attendance_points.length + ")";
          item.style.color = "#111827";
          item.style.fontWeight = "600";
          legend.appendChild(item);
        }
      })
      .catch(error => console.error("Could not load visit map data.", error));
  });
})();
