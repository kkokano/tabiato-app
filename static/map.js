const state = JSON.parse(document.querySelector("#state").textContent);
const japan = state.mode === "japan";
const worldBounds = L.latLngBounds([-60, -180], [75, 180]);
const map = L.map("map", {
  zoomSnap: 0.1,
  minZoom: 0,
  maxBounds: japan ? null : worldBounds,
  maxBoundsViscosity: 1,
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
  : worldBounds;

if (!japan) {
  // 表示枠が南北の範囲より高いと、移動を制限しても上下に余白が出る。
  function updateMinZoom() {
    const north = map.project(worldBounds.getNorthEast(), 0);
    const south = map.project(worldBounds.getSouthWest(), 0);
    const zoom = map.getScaleZoom(map.getSize().y / (south.y - north.y), 0);
    const step = map.options.zoomSnap;
    map.setMinZoom(Math.max(0, Math.ceil(zoom / step) * step));
  }
  updateMinZoom();
  map.on("resize", updateMinZoom);
}
// 同じタブでページを開き直したとき、日本と世界で別々に表示位置を復元する。
const viewKey = "tabiato.map." + state.mode;
// 日本地図のメルカトル図法では極付近を表示できない。
const maxLatitude = japan ? L.Projection.SphericalMercator.MAX_LATITUDE : 90;

function restoreView() {
  try {
    const view = JSON.parse(sessionStorage.getItem(viewKey));
    if (
      view &&
      [view.lat, view.lng, view.zoom].every(Number.isFinite) &&
      Math.abs(view.lat) <= maxLatitude &&
      (japan || worldBounds.contains([view.lat, view.lng])) &&
      Math.abs(view.lng) <= 180 &&
      view.zoom >= 0 &&
      view.zoom <= map.getMaxZoom()
    ) {
      map.setView([view.lat, view.lng], Math.max(view.zoom, map.getMinZoom()));
      return;
    }
  } catch {
    // 保存データが壊れている場合や、ブラウザで保存が禁止されている場合も初期表示にする。
  }
  map.fitBounds(bounds, { padding: [8, 8] });
}

// 初期表示の moveend も受け取り、地図を操作せず一覧から選んだときも縮尺を保つ。
map.on("moveend", () => {
  const { lat, lng } = map.getCenter();
  try {
    sessionStorage.setItem(viewKey, JSON.stringify({ lat, lng, zoom: map.getZoom() }));
  } catch {
    // 保存できなくても地図の操作は続けられるようにする。
  }
});
restoreView();

const batch = document.querySelector("#batch");
if (batch) map.doubleClickZoom.disable();
else map.doubleClickZoom.enable();

const choices = document.querySelector("#choices");

// 選択した地名を送信用の入力と一緒に追加し、地図の移動や再読み込みを避ける。
function toggleRegion(layer, id, name, original) {
  const item = document.getElementById("choice-" + id);
  if (item) {
    item.remove();
    layer.setStyle(original);
  } else {
    const label = document.createElement("span");
    label.id = "choice-" + id;
    label.textContent = name;
    const input = document.createElement("input");
    input.type = "hidden";
    input.name = "region_ids";
    input.value = id;
    label.append(input);
    choices.append(label);
    layer.setStyle({ fillColor: "#ffb347", color: "#954500", weight: 2 });
  }
  const count = choices.childElementCount;
  batch.querySelector("output").textContent = count + "件";
  for (const button of batch.querySelectorAll("button")) button.disabled = !count;
}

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
      const { fillColor, color, weight } = layer.options;
      layer.on("click", () => {
        if (batch) toggleRegion(layer, id, name, { fillColor, color, weight });
        else location.assign("/?map=" + state.mode + "&region=" + id);
      });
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
