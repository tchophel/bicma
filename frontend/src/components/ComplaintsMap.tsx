import { useEffect, useRef } from "react";
import { Control, DivIcon, LatLngBounds, LayerGroup, Map as LeafletMap, Marker, Polygon, Polyline, TileLayer } from "leaflet";
import { useNavigate } from "react-router-dom";
import { BHUTAN_BORDER } from "../data/bhutanBorder";
import { DZONGKHAG_LINES } from "../data/bhutanDzongkhagLines";
import { houseIcon } from "./houseIcon";
import "leaflet/dist/leaflet.css";

export interface Place { id: string; reference: string; lat: number; lng: number; status: string; category: string; place: string }

const esri = (name: string, maxZoom: number) => new TileLayer(`https://server.arcgisonline.com/ArcGIS/rest/services/${name}/MapServer/tile/{z}/{y}/{x}`, { maxZoom, attribution: "Tiles &copy; Esri" });
const safe = (t: string) => t.replace(/[<>&"]/g, "");

/** A map of Bhutan with a house marker for every complaint that has a marked place. Click a house for its reference and a link to the complaint. */
export function ComplaintsMap({ places }: { places: Place[] }) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<LeafletMap | null>(null);
  const layer = useRef<LayerGroup | null>(null);
  const nav = useNavigate();
  const go = useRef(nav);
  go.current = nav;
  const bounds = useRef(new LatLngBounds(BHUTAN_BORDER));

  useEffect(() => {
    if (!el.current || map.current) return;
    const m = new LeafletMap(el.current, { scrollWheelZoom: false, maxBounds: bounds.current.pad(0.7), maxBoundsViscosity: 0.8 });
    m.fitBounds(bounds.current, { animate: false });
    const satellite = esri("World_Imagery", 19), streets = esri("World_Street_Map", 19), topo = esri("World_Topo_Map", 19);
    const light = new TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, className: "tiles-light", attribution: "Tiles &copy; Esri" });
    satellite.addTo(m);
    const paths = new TileLayer("https://server.arcgisonline.com/ArcGIS/rest/services/Reference/World_Transportation/MapServer/tile/{z}/{y}/{x}", { maxZoom: 19, attribution: "Tiles &copy; Esri" });
    paths.addTo(m);
    new Control.Layers({ Satellite: satellite, Light: light, Streets: streets, Topographic: topo }, { "Roads and paths": paths }, { position: "topright", collapsed: false }).addTo(m);
    m.getContainer().classList.add("on-satellite");
    // cover everything outside Bhutan, then the Dzongkhag outlines with their names and the border line
    new Polygon([[[-85, -180], [-85, 180], [85, 180], [85, -180]], BHUTAN_BORDER], { stroke: false, fillColor: "#e9ecef", fillOpacity: 0.5, interactive: false }).addTo(m);
    const casings: Polyline[] = [], lines: Polyline[] = [];
    for (const dz of DZONGKHAG_LINES) {
      const ring = [...dz.ring, dz.ring[0]];
      casings.push(new Polyline(ring, { weight: 4, opacity: 0.55, interactive: false }).addTo(m));
      lines.push(new Polyline(ring, { weight: 1.8, opacity: 1, interactive: false }).addTo(m));
      new Marker(dz.at, { icon: new DivIcon({ className: "dz-label", html: `<span>${dz.name.replace(/[<>&]/g, "")}</span>`, iconSize: [0, 0] }), interactive: false, keyboard: false }).addTo(m);
    }
    const styleLines = (sat: boolean) => {
      casings.forEach((c) => c.setStyle({ color: sat ? "#000000" : "#ffffff" }));
      lines.forEach((l) => l.setStyle({ color: sat ? "#ffffff" : "#4a3b2e" }));
    };
    styleLines(true);
    new Polyline([...BHUTAN_BORDER, BHUTAN_BORDER[0]], { color: "#f58220", weight: 3, interactive: false }).addTo(m);
    m.on("baselayerchange", (e: { layer: unknown }) => { const sat = e.layer === satellite; m.getContainer().classList.toggle("on-satellite", sat); styleLines(sat); });
    layer.current = new LayerGroup().addTo(m);
    map.current = m;
    return () => { m.remove(); map.current = null; layer.current = null; };
  }, []);

  useEffect(() => {
    const m = map.current, g = layer.current;
    if (!m || !g) return;
    g.clearLayers();
    for (const p of places) {
      const mk = new Marker([p.lat, p.lng], { icon: houseIcon, title: p.reference }).addTo(g);
      mk.bindPopup(`<strong>${safe(p.reference)}</strong><br>${safe(p.category)}${p.category ? "<br>" : ""}${safe(p.place)}${p.place ? "<br>" : ""}<em>${safe(p.status)}</em><br><a href="/staff/complaints/${encodeURIComponent(p.id)}" data-open="${encodeURIComponent(p.id)}">Open the complaint</a>`);
    }
    if (places.length) m.fitBounds(new LatLngBounds(places.map((p) => [p.lat, p.lng] as [number, number])), { padding: [40, 40], maxZoom: 15, animate: false });
    else m.fitBounds(bounds.current, { animate: false });
  }, [places]);

  // a link inside a popup opens the complaint without reloading the page
  useEffect(() => {
    const root = el.current;
    const click = (e: MouseEvent) => {
      const a = (e.target as HTMLElement).closest("a[data-open]") as HTMLAnchorElement | null;
      if (a && !e.metaKey && !e.ctrlKey) { e.preventDefault(); go.current(`/staff/complaints/${a.dataset.open}`); }
    };
    root?.addEventListener("click", click);
    return () => root?.removeEventListener("click", click);
  }, []);

  return <div className="complaints-map" ref={el} role="region" aria-label="Map of complaints" />;
}
