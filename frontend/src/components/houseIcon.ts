import { DivIcon } from "leaflet";

/** A map marker shaped like a house, used for the place of a complaint. */
export const houseIcon = new DivIcon({
  className: "house-marker",
  html: '<svg viewBox="0 0 32 40" width="32" height="40" aria-hidden="true"><path d="M16 39C9 28 3 22 3 14a13 13 0 0 1 26 0c0 8-6 14-13 25z" fill="#d9601a" stroke="#fff" stroke-width="2"/><path d="M16 7 7.5 14.5h2.5V22h4.5v-5h3v5H22v-7.5h2.5z" fill="#fff"/></svg>',
  iconSize: [32, 40], iconAnchor: [16, 39], popupAnchor: [0, -36],
});
