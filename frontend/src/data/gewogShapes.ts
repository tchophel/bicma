// Outlines of the 205 Gewogs, loaded the first time a Gewog is chosen (about 230 KB, so it is not part of the main page).
// Source: OCHA ROAP / Humanitarian Data Exchange administrative boundaries (level 2) via geoBoundaries (CC BY 3.0 IGO), simplified.
export type GewogShape = { d: string; c: [number, number]; r: [number, number][][] };  // Dzongkhag name, a point inside, outlines as [lat, lng]

let pending: Promise<Record<string, GewogShape>> | null = null;
export function loadGewogShapes(): Promise<Record<string, GewogShape>> {
  pending ??= fetch("/data/gewogs.json").then((r) => { if (!r.ok) throw new Error("Could not load the Gewog outlines."); return r.json(); }).catch((e) => { pending = null; throw e; });
  return pending;
}

/** Is the point inside the Gewog (ray casting against each outline)? */
export function inGewog(shape: GewogShape, lat: number, lng: number): boolean {
  return shape.r.some((ring) => {
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const [yi, xi] = ring[i], [yj, xj] = ring[j];
      if (yi > lat !== yj > lat && lng < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) inside = !inside;
    }
    return inside;
  });
}
