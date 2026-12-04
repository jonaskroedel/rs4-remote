// Gemeinsamer Zustand, kleiner Event-Bus und DOM-Helfer. Keine Abhaengigkeiten zu anderen Modulen.
export const $ = id => document.getElementById(id);

const bus = new EventTarget();
export const on = (type, fn) => bus.addEventListener(type, e => fn(e.detail));
export const emit = (type, detail) => bus.dispatchEvent(new CustomEvent(type, { detail }));

// textContent nur schreiben, wenn sich der Text geaendert hat (spart DOM-Arbeit bei 15-30 Updates/s)
const cache = new Map();
export function setText(id, text) {
  text = String(text);
  if (cache.get(id) === text) return;
  cache.set(id, text);
  $(id).textContent = text;
}

export const state = {
  max: null,          // Server-Grenze der Stickwerte (0..1)
  connected: false,   // Gimbal verbunden
  att: null,          // [pan, tilt, roll] in Grad laut Telemetrie
  attAt: 0,           // performance.now() beim letzten Telemetrie-Paket
  target: null,       // Ziel auf der Karte {pan, tilt}
  joy: { x: 0, y: 0 },
  joyDrag: false,
  keys: {},
  trackOn: false,
  trackCmd: null,     // {pan, tilt} in Stickeinheiten, solange der Tracker ein Gesicht sieht
};

export const store = {
  get: (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
};
