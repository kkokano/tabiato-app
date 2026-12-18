const state = JSON.parse(document.querySelector("#state").textContent);
const japan = state.mode === "japan";
const map = L.map("map", {
  zoomSnap: 0.1,
  minZoom: 0,
  maxZoom: 11,
  crs: japan ? L.CRS.EPSG3857 : L.CRS.EPSG4326,
});
// 下部固定のパネルを開き、地図が表示領域からはみ出すときだけ位置を合わせる。
if (state.region && window.matchMedia("(width < 640px), (max-height: 520px)").matches) {
  map.getContainer().scrollIntoView({ block: "nearest" });
}
const bounds = japan
  ? [
      [25, 126],
      [46, 146],
    ]
  : [
      [-84, -180],
      [84, 180],
    ];
map.fitBounds(bounds, { padding: [8, 8] });

async function draw() {
  const response = await fetch("/static/data/" + state.mode + ".geojson");
  const data = await response.json();
  const front = [];
  let selected;
  L.geoJSON(data, {
    style({ properties: { id } }) {
      const active = id === state.region?.id || state.focus.includes(id);
      return {
        color: active ? "#123847" : "#ffffff",
        weight: active ? 3 : 0.8,
        fillColor: state.visited.includes(id) ? "#169990" : "#c3ced2",
        fillOpacity: 1,
      };
    },
    onEachFeature({ properties: { id, name } }, layer) {
      const active = id === state.region?.id;
      layer.on("click", () =>
        location.assign("/?map=" + state.mode + "&region=" + id),
      );
      if (active) selected = layer;
      if (active || state.focus.includes(id)) front.push(layer);
      if (!active) layer.bindTooltip(name, { sticky: true });
    },
  }).addTo(map);
  for (const layer of front) layer.bringToFront();
  if (selected) {
    selected.bringToFront();
    // 離島を含む地域でも主な陸地の上に名前を置く
    const parts = selected.getLatLngs().map((poly) => poly[0]);
    const area = (ring) =>
      Math.abs(
        ring
          .slice(1)
          .reduce(
            (sum, p, i) => sum + p.lat * ring[i].lng - p.lng * ring[i].lat,
            0,
          ),
      );
    const main = parts.sort((a, b) => area(b) - area(a))[0];
    const center = L.PolyUtil.polygonCenter(main, map.options.crs);
    if (!map.getBounds().contains(center)) map.panTo(center);
    selected
      .bindTooltip(state.region.name, { permanent: true, direction: "top" })
      .openTooltip(center);
  }
}
draw().catch(
  () =>
    (document.querySelector("#map").textContent = "地図を読み込めませんでした"),
);
