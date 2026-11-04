(() => {
  const source = document.getElementById("beneficiary-map-data");
  if (!source) return;
  const features = JSON.parse(source.textContent).features;
  const find = (name) => document.querySelector(`[data-map-${name}]`);
  const search = find("search");
  const status = find("status");
  const cbfSelect = find("cbf");
  const list = find("list");
  const photoGrid = find("photo-grid");
  const dialog = find("photo-dialog");
  const definitions = {
    validated: { label: "Validated", symbol: "✓", color: "#087f5b" },
    failed: { label: "Needs attention", symbol: "!", color: "#c2410c" },
    unassessed: { label: "Not assessed", symbol: "?", color: "#52677d" },
  };
  const cbfName = (item) => String(item.cbf || "").trim();
  const recordUrl = (item) => item.record_url || `/records/${encodeURIComponent(item.record_id)}`;
  const dateLabel = (date) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(date || "")) return date || "Date unknown";
    return new Intl.DateTimeFormat("en-GB", { day: "numeric", month: "short", year: "numeric" }).format(new Date(`${date}T12:00:00`));
  };
  const element = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };
  function resultPill(item) {
    const definition = definitions[item.status];
    const pill = element("span", `map-status is-${item.status}`, `${definition.symbol} ${definition.label}`);
    return pill;
  }
  const counts = { validated: 0, failed: 0, unassessed: 0 };
  features.forEach(({ properties: item }) => counts[item.status]++);
  find("total").textContent = features.length;
  Object.keys(counts).forEach((key) => { find(key).textContent = counts[key]; });
  [...new Set(features.map(({ properties: item }) => cbfName(item)).filter(Boolean))]
    .sort((a, b) => a.localeCompare(b)).forEach((name) => {
      const option = element("option", "", name);
      option.value = name;
      cbfSelect.append(option);
    });

  let map;
  let fieldLayer;
  let markerLayer;
  let activeBasemap;
  let selectedFeatures = [];
  let gallery = [];
  let photoLimit = 12;
  let photoIndex = 0;
  const shapes = new Map();
  const markers = new Map();
  const canvas = document.getElementById("beneficiary-map");
  const basemaps = {};
  if (window.L) {
    map = L.map(canvas, { scrollWheelZoom: false }).setView([1.4, 34.6], 9);
    basemaps.street = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors', maxZoom: 19,
    });
    basemaps.satellite = L.tileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", {
      attribution: 'Source: Esri, Vantor, Earthstar Geographics, and the GIS User Community', maxZoom: 19,
    });
    activeBasemap = basemaps.street.addTo(map);
    L.control.scale({ imperial: false }).addTo(map);
  } else {
    canvas.classList.add("map-unavailable");
    canvas.textContent = "The interactive map could not load. You can still explore beneficiaries, CBF groups and photos on this page.";
    find("fit").disabled = true;
  }

  function fitFields() {
    if (map && fieldLayer && selectedFeatures.length) map.fitBounds(fieldLayer.getBounds().pad(.12), { maxZoom: 16 });
  }
  function focusFeature(item) {
    if (!map) {
      window.location.assign(recordUrl(item));
      return;
    }
    const shape = shapes.get(item.record_id);
    if (!shape) return;
    const bounds = shape.getBounds ? shape.getBounds() : L.latLngBounds([shape.getLatLng()]);
    map.fitBounds(bounds.pad(.35), { maxZoom: 17, animate: false });
    if (markers.has(item.record_id)) markers.get(item.record_id).openPopup();
    else {
      const center = shape.getLatLng ? shape.getLatLng() : shape.getBounds().getCenter();
      L.popup({ maxWidth: 300, minWidth: 230 }).setLatLng(center).setContent(details(item)).openOn(map);
    }
    list.querySelectorAll(".map-result").forEach((button) => {
      button.classList.toggle("is-active", button.dataset.recordId === String(item.record_id));
    });
  }
  function thumbnail(photo, item, className = "") {
    const button = element("button", `map-photo-thumb ${className}`);
    button.type = "button";
    button.setAttribute("aria-label", `View follow-up photo of ${item.name}, ${dateLabel(photo.date)}`);
    const image = element("img");
    image.alt = `Follow-up photo of ${item.name}`;
    image.loading = "lazy";
    image.decoding = "async";
    const fallback = element("span", "map-photo-fallback", className.includes("map-list-photo") ? "View photo ↗" : "Preview unavailable · Open photo ↗");
    fallback.hidden = true;
    image.addEventListener("error", () => { image.hidden = true; fallback.hidden = false; });
    image.src = photo.thumbnail_url || photo.url;
    button.append(image, fallback);
    button.addEventListener("click", () => openPhoto(photo, item));
    return button;
  }
  function details(item) {
    const wrap = element("div", "map-feature-details");
    wrap.append(resultPill(item), element("h3", "", item.name), element("p", "", `${item.uid || "No ID"} · ${item.village || "Village unknown"}`));
    wrap.append(element("p", "", `CBF: ${cbfName(item) || "Unassigned"}`));
    const check = (value) => value === null || value === undefined ? "Not assessed" : value ? "Passed" : "Not met";
    wrap.append(element("p", "map-feature-checks", `RVO: ${check(item.rvo_passed)} · Project: ${check(item.project_passed)}`));
    if (item.outcome) wrap.append(element("p", "", `Household outcome: ${item.outcome}`));
    wrap.append(element("p", "", `Mapped visit: ${dateLabel(item.date)} · ${item.training_count} training ${item.training_count === 1 ? "type" : "types"} received`));
    if (item.photos?.length) {
      wrap.append(thumbnail(item.photos[0], item, "map-popup-photo"));
      wrap.append(element("p", "", `${item.photos.length} saved ${item.photos.length === 1 ? "photo" : "photos"} · select to enlarge`));
    }
    const link = element("a", "", "Open beneficiary record ↗");
    link.href = recordUrl(item);
    wrap.append(link);
    return wrap;
  }
  function renderMap() {
    if (!map) return;
    if (fieldLayer) map.removeLayer(fieldLayer);
    if (markerLayer) map.removeLayer(markerLayer);
    shapes.clear(); markers.clear();
    fieldLayer = L.geoJSON({ type: "FeatureCollection", features: selectedFeatures }, {
      style: ({ properties: item }) => ({ color: definitions[item.status].color, weight: 2.5, fillOpacity: .22, dashArray: item.status === "unassessed" ? "5 4" : undefined }),
      pointToLayer: (_feature, latlng) => L.circleMarker(latlng, { radius: 0, opacity: 0, fillOpacity: 0, interactive: false }),
      onEachFeature: (feature, shape) => {
        shapes.set(feature.properties.record_id, shape);
        shape.on("click", () => focusFeature(feature.properties));
      },
    }).addTo(map);
    renderMarkers();
    fitFields();
  }
  function renderMarkers() {
    if (!map || !fieldLayer) return;
    if (markerLayer) map.removeLayer(markerLayer);
    markerLayer = L.layerGroup().addTo(map);
    markers.clear();
    const groups = new Map();
    selectedFeatures.forEach(({ properties: item }) => {
      const shape = shapes.get(item.record_id);
      const center = shape.getLatLng ? shape.getLatLng() : shape.getBounds().getCenter();
      const point = map.project(center);
      const key = `${Math.floor(point.x / 48)}:${Math.floor(point.y / 48)}`;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push({ item, center });
    });
    const clusters = [...groups.values()].map((members) => ({
      members,
      x: members.reduce((sum, member) => sum + map.project(member.center).x, 0) / members.length,
      y: members.reduce((sum, member) => sum + map.project(member.center).y, 0) / members.length,
    }));
    // Neighboring grid cells can put circles on the same border. Merge close
    // centers so the overview remains legible even in very dense villages.
    for (let first = 0; first < clusters.length; first++) {
      for (let second = first + 1; second < clusters.length; second++) {
        const a = clusters[first];
        const b = clusters[second];
        if (Math.hypot(a.x - b.x, a.y - b.y) >= 46) continue;
        const total = a.members.length + b.members.length;
        a.x = (a.x * a.members.length + b.x * b.members.length) / total;
        a.y = (a.y * a.members.length + b.y * b.members.length) / total;
        a.members.push(...b.members);
        clusters.splice(second, 1);
        first = -1;
        break;
      }
    }
    clusters.forEach(({ members }) => {
      if (members.length > 1) {
        const totals = { validated: 0, failed: 0, unassessed: 0 };
        members.forEach(({ item }) => totals[item.status]++);
        const greenEnd = totals.validated / members.length * 100;
        const orangeEnd = greenEnd + totals.failed / members.length * 100;
        const description = `${members.length} beneficiaries: ${Object.keys(totals).map((key) => `${totals[key]} ${definitions[key].label.toLowerCase()}`).join(", ")}`;
        const center = L.latLng(
          members.reduce((sum, member) => sum + member.center.lat, 0) / members.length,
          members.reduce((sum, member) => sum + member.center.lng, 0) / members.length,
        );
        const cluster = L.marker(center, {
          icon: L.divIcon({ className: "map-field-icon", html: `<span class="map-field-cluster" style="background:conic-gradient(${definitions.validated.color} 0% ${greenEnd}%,${definitions.failed.color} ${greenEnd}% ${orangeEnd}%,${definitions.unassessed.color} ${orangeEnd}% 100%)"><span>${members.length}</span></span>`, iconSize: [40, 40], iconAnchor: [20, 20] }),
          title: `${description}. Select to explore.`, alt: description,
        }).addTo(markerLayer);
        cluster.bindTooltip(element("span", "", description));
        cluster.on("click", () => {
          if (map.getZoom() < 18) {
            map.fitBounds(L.latLngBounds(members.map((member) => member.center)).pad(.2), { maxZoom: Math.min(18, map.getZoom() + 3) });
          } else {
            const content = element("div", "map-cluster-members");
            content.append(element("strong", "", `${members.length} beneficiaries nearby`));
            members.forEach(({ item }) => {
              const button = element("button", "map-cluster-member", `${definitions[item.status].symbol} ${item.name}`);
              button.type = "button";
              button.addEventListener("click", () => focusFeature(item));
              content.append(button);
            });
            cluster.bindPopup(content, { maxHeight: 260 }).openPopup();
          }
        });
        return;
      }
      const { item, center } = members[0];
      const definition = definitions[item.status];
      const marker = L.marker(center, {
        icon: L.divIcon({ className: "map-field-icon", html: `<span class="map-field-symbol is-${item.status}" aria-hidden="true">${definition.symbol}</span>`, iconSize: [24, 24], iconAnchor: [12, 12] }),
        title: `${item.name} · ${definition.label}`, alt: `${item.name}: ${definition.label}`, riseOnHover: true,
        zIndexOffset: item.status === "failed" ? 200 : item.status === "unassessed" ? 100 : 0,
      }).bindPopup(() => details(item), { maxWidth: 300, minWidth: 230 });
      marker.bindTooltip(element("span", "", `${item.name} · ${definition.label}`));
      marker.addTo(markerLayer);
      markers.set(item.record_id, marker);
    });
  }
  if (map) map.on("zoomend", renderMarkers);
  function renderGroups(available) {
    const groups = new Map();
    available.forEach(({ properties: item }) => {
      const name = cbfName(item);
      if (!name) return;
      if (!groups.has(name)) groups.set(name, { total: 0, validated: 0, failed: 0, unassessed: 0 });
      const group = groups.get(name);
      group.total++; group[item.status]++;
    });
    const target = find("cbf-list");
    target.replaceChildren();
    find("cbf-visible").textContent = groups.size;
    find("cbf-clear").hidden = cbfSelect.value === "all";
    [...groups].sort(([a], [b]) => a.localeCompare(b)).forEach(([name, group]) => {
      const button = element("button", "map-cbf-item");
      button.type = "button";
      button.dataset.cbf = name;
      button.setAttribute("aria-pressed", String(cbfSelect.value === name));
      const heading = element("span", "map-cbf-item-heading");
      heading.append(element("strong", "", name), element("span", "", `${group.total} ${group.total === 1 ? "field" : "fields"}`));
      const breakdown = Object.keys(definitions).map((key) => `${group[key]} ${definitions[key].label.toLowerCase()}`).join(", ");
      const bar = element("span", "map-cbf-breakdown");
      bar.setAttribute("aria-hidden", "true");
      Object.keys(definitions).forEach((key) => {
        const segment = element("i", `is-${key}`);
        segment.style.width = `${100 * group[key] / group.total}%`;
        bar.append(segment);
      });
      button.append(heading, bar, element("small", "", breakdown));
      button.addEventListener("click", () => {
        cbfSelect.value = name; render();
        [...target.children].find((child) => child.dataset.cbf === name)?.focus();
      });
      target.append(button);
    });
    if (!groups.size) target.append(element("p", "map-empty", "No CBF groups match these filters."));
  }
  function renderList() {
    list.replaceChildren();
    selectedFeatures.forEach(({ properties: item }) => {
      const row = element("article", "map-result-row");
      const button = element("button", "map-result");
      button.type = "button";
      button.dataset.recordId = item.record_id;
      button.append(element("strong", "", item.name), resultPill(item));
      button.append(element("small", "", `${item.uid || "No ID"} · ${item.village || "Village unknown"}`));
      button.append(element("small", "", `CBF: ${cbfName(item) || "Unassigned"} · ${dateLabel(item.date)}`));
      button.addEventListener("click", () => focusFeature(item));
      row.append(button);
      if (item.photos?.length) {
        const preview = thumbnail(item.photos[0], item, "map-list-photo");
        preview.append(element("span", "map-photo-number", `${item.photos.length} ${item.photos.length === 1 ? "photo" : "photos"}`));
        row.append(preview);
      }
      list.append(row);
    });
    find("visible").textContent = selectedFeatures.length;
    find("empty").hidden = selectedFeatures.length > 0;
  }
  function appendGallery() {
    const fragment = document.createDocumentFragment();
    gallery.slice(photoGrid.childElementCount, photoLimit).forEach(({ photo, item }) => {
      const card = element("article", "map-photo-card");
      const preview = thumbnail(photo, item);
      preview.append(element("span", `map-photo-result is-${item.status}`, `${definitions[item.status].symbol} ${definitions[item.status].label}`));
      const caption = element("div", "map-photo-card-caption");
      const locate = element("button", "map-photo-owner", item.name);
      locate.type = "button";
      locate.setAttribute("aria-label", `Show ${item.name} on the map`);
      locate.addEventListener("click", () => { canvas.scrollIntoView({ behavior: "smooth", block: "center" }); focusFeature(item); });
      caption.append(locate, element("span", "", `${cbfName(item) || "No CBF assigned"} · ${dateLabel(photo.date)}`));
      card.append(preview, caption);
      fragment.append(card);
    });
    photoGrid.append(fragment);
    find("photo-more").hidden = photoGrid.childElementCount >= gallery.length;
  }
  function render() {
    const query = search.value.trim().toLocaleLowerCase();
    const available = features.filter(({ properties: item }) =>
      (status.value === "all" || item.status === status.value) &&
      [item.name, item.uid, item.village, item.cbf].some((part) => String(part || "").toLocaleLowerCase().includes(query)));
    selectedFeatures = available.filter(({ properties: item }) => cbfSelect.value === "all" || cbfName(item) === cbfSelect.value);
    find("context").textContent = `${cbfSelect.value === "all" ? "All CBF groups" : cbfSelect.value} · ${selectedFeatures.length} ${selectedFeatures.length === 1 ? "beneficiary" : "beneficiaries"}`;
    renderMap(); renderGroups(available); renderList();
    gallery = selectedFeatures.flatMap(({ properties: item }) => (item.photos || []).map((photo) => ({ photo, item })))
      .sort((a, b) => String(b.photo.date).localeCompare(String(a.photo.date)) || a.item.name.localeCompare(b.item.name));
    photoLimit = 12;
    photoGrid.replaceChildren();
    find("photo-count").textContent = gallery.length;
    find("photo-empty").hidden = gallery.length > 0;
    appendGallery();
  }
  function showPhoto() {
    const { photo, item } = gallery[photoIndex];
    find("photo-title").textContent = item.name;
    find("photo-caption").textContent = `${cbfName(item) || "No CBF assigned"} · Follow-up ${dateLabel(photo.date)}`;
    find("photo-position").textContent = `${photoIndex + 1} / ${gallery.length}`;
    find("photo-prev").disabled = photoIndex === 0;
    find("photo-next").disabled = photoIndex === gallery.length - 1;
    find("photo-original").href = photo.url;
    find("photo-record").href = recordUrl(item);
    const image = find("photo-image");
    image.hidden = false;
    find("photo-error").hidden = true;
    image.alt = `Follow-up photo of ${item.name}, ${dateLabel(photo.date)}`;
    image.src = photo.url;
  }
  function openPhoto(photo, item) {
    photoIndex = gallery.findIndex((entry) => entry.photo.url === photo.url && entry.item.record_id === item.record_id);
    if (photoIndex < 0) return;
    showPhoto();
    if (!dialog.open) dialog.showModal();
  }
  find("photo-image").addEventListener("error", () => { find("photo-image").hidden = true; find("photo-error").hidden = false; });
  find("photo-close").addEventListener("click", () => dialog.close());
  find("photo-prev").addEventListener("click", () => { if (photoIndex > 0) { photoIndex--; showPhoto(); } });
  find("photo-next").addEventListener("click", () => { if (photoIndex < gallery.length - 1) { photoIndex++; showPhoto(); } });
  dialog.addEventListener("keydown", (event) => {
    if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
      event.preventDefault();
      find(event.key === "ArrowLeft" ? "photo-prev" : "photo-next").click();
    }
  });
  dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
  find("photo-locate").addEventListener("click", () => {
    const item = gallery[photoIndex].item;
    dialog.close(); canvas.scrollIntoView({ behavior: "smooth", block: "center" }); focusFeature(item);
  });
  find("photo-more").addEventListener("click", () => { photoLimit += 12; appendGallery(); });
  find("fit").addEventListener("click", fitFields);
  search.addEventListener("input", render);
  status.addEventListener("change", render);
  cbfSelect.addEventListener("change", render);
  find("cbf-clear").addEventListener("click", () => { cbfSelect.value = "all"; render(); });
  find("reset").addEventListener("click", () => { search.value = ""; status.value = "all"; cbfSelect.value = "all"; render(); });
  find("basemap").addEventListener("change", (event) => {
    if (!map) return;
    map.removeLayer(activeBasemap);
    activeBasemap = basemaps[event.target.value].addTo(map);
  });
  const tabs = [...document.querySelectorAll("[data-map-tab]")];
  tabs.forEach((tab, index) => {
    tab.addEventListener("click", () => {
      tabs.forEach((other) => { other.setAttribute("aria-selected", String(other === tab)); other.tabIndex = other === tab ? 0 : -1; });
      document.querySelectorAll("[data-map-panel]").forEach((panel) => { panel.hidden = panel.dataset.mapPanel !== tab.dataset.mapTab; });
    });
    tab.addEventListener("keydown", (event) => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        event.preventDefault();
        const next = event.key === "Home" ? 0 : event.key === "End" ? tabs.length - 1 : (index + (event.key === "ArrowRight" ? 1 : tabs.length - 1)) % tabs.length;
        tabs[next].click(); tabs[next].focus();
      }
    });
  });
  const requestedId = new URLSearchParams(window.location.search).get("record_id");
  const requested = features.find(({ properties: item }) => String(item.record_id) === requestedId);
  if (requested) search.value = requested.properties.uid || requested.properties.name;
  render();
  if (requested) focusFeature(requested.properties);
})();
