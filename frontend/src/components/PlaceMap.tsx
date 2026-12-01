import { useEffect, useRef } from "react";
import { Control, LatLngBounds, Map as LeafletMap, Marker, Polygon, TileLayer } from "leaflet";
import { DZONGKHAG_LINES } from "../data/bhutanDzongkhagLines";
import { BHUTAN, inBhutan } from "./MapPicker";
import { houseIcon } from "./houseIcon";
import "leaflet/dist/leaflet.css";

const esri = (name: string, maxZoom: number) => new TileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/${name}/MapServer/tile/{z}/{y}/{x}`, { maxZoom, attribution: "Tiles &copy; Esri" });

/** A small read-only map with a house marker where the complaint's issue is. Shows nothing when no place was marked. */
export function PlaceMap({ lat, lng, label, dzongkhag }: { lat: string | number | null | undefined; lng: string | number | null | undefined; label?: string; dzongkhag?: string }) {
  const el = useRef<HTMLDivElement>(null);
  const a = Number(lat), b = Number(lng);
  const ok = lat != null && lng != null && lat !== "" && lng !== "" && Number.isFinite(a) && Number.isFinite(b) && inBhutan(a, b);
  // no house marked: show the whole Dzongkhag where the issue is instead
  const dz = !ok && dzongkhag ? DZONGKHAG_LINES.find((d) => d.name.toLowerCase() === dzongkhag.trim().toLowerCase()) : undefined;
  useEffect(() => {
    if (ok || !dz || !el.current) return;
    const m = new LeafletMap(el.current, { scrollWheelZoom: false });
    const streets = new TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Tiles &copy; Esri" });
    const satellite = new TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Tiles &copy; Esri" });
    streets.addTo(m);
    new Control.Layers({ Streets: streets, Satellite: satellite }, undefined, { position: "topright", collapsed: false }).addTo(m);
    const shape = new Polygon(dz.ring, { color: "#f58220", weight: 3, fillColor: "#f58220", fillOpacity: 0.18 }).addTo(m);
    shape.bindTooltip(dz.name.replace(/[<>&]/g, ""), { permanent: true, direction: "center" });
    m.fitBounds(shape.getBounds(), { padding: [20, 20], animate: false });
    return () => { m.remove(); };
  }, [ok, dz]);
  useEffect(() => {
    if (!ok || !el.current) return;
    const m = new LeafletMap(el.current, { center: [a, b], zoom: 17, scrollWheelZoom: false });
    const satellite = esri("World_Imagery", 19), streets = esri("World_Street_Map", 19);
    satellite.addTo(m);
    new Control.Layers({ Satellite: satellite, Streets: streets }, undefined, { position: "topright", collapsed: false }).addTo(m);
    const mk = new Marker([a, b], { icon: houseIcon, title: label || "Place of the issue" }).addTo(m);
    if (label) mk.bindPopup(label.replace(/[<>&]/g, ""));
    m.fitBounds(new LatLngBounds([[BHUTAN.lat[0], BHUTAN.lng[0]], [BHUTAN.lat[1], BHUTAN.lng[1]]]), { animate: false });
    m.setView([a, b], 17, { animate: false });
    return () => { m.remove(); };
  }, [ok, a, b, label]);
  if (!ok && !dz) return null;
  return <div className="place-map" ref={el} role="img" aria-label={`Map with the place of the issue${label ? `: ${label}` : ""}`} />;
}
