(function () {
  const el = document.getElementById("attendance-map");
  if (!el || typeof maplibregl === "undefined") return;

  const checkIn = [Number(el.dataset.checkInLng), Number(el.dataset.checkInLat)];
  const points = [{position: checkIn, color: "#0b6e4f", label: el.dataset.checkInLabel,
    time: el.dataset.checkInTime, accuracy: el.dataset.checkInAccuracy}];

  if (el.dataset.checkOutLat && el.dataset.checkOutLng) {
    points.push({
      position: [Number(el.dataset.checkOutLng), Number(el.dataset.checkOutLat)],
      color: "#d1495b",
      label: el.dataset.checkOutLabel,
      time: el.dataset.checkOutTime,
      accuracy: el.dataset.checkOutAccuracy
    });
  }

  const map = new maplibregl.Map({
    container: el,
    style: "https://tiles.openfreemap.org/styles/positron",
    center: checkIn,
    zoom: 16
  });
  map.addControl(new maplibregl.NavigationControl(), "top-right");

  map.on("load", function () {
    const bounds = new maplibregl.LngLatBounds();
    points.forEach(point => {
      bounds.extend(point.position);
      const popup = document.createElement("div");
      const title = document.createElement("strong");
      title.textContent = point.label;
      popup.appendChild(title);
      const time = document.createElement("div");
      time.textContent = point.time;
      popup.appendChild(time);
      const accuracy = document.createElement("div");
      accuracy.textContent = el.dataset.accuracyLabel + ": ±" + point.accuracy + " m";
      popup.appendChild(accuracy);

      new maplibregl.Marker({color: point.color})
        .setLngLat(point.position)
        .setPopup(new maplibregl.Popup().setDOMContent(popup))
        .addTo(map);
    });

    if (points.length > 1) {
      map.fitBounds(bounds, {padding: 30, maxZoom: 16});
    } else {
      map.setCenter(checkIn);
    }
  });
})();
