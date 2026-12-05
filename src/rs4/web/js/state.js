// Shared state, a small event bus and DOM helpers. No dependencies on other modules.
export const $ = id => document.getElementById(id);

const bus = new EventTarget();
export const on = (type, fn) => bus.addEventListener(type, e => fn(e.detail));
export const emit = (type, detail) => bus.dispatchEvent(new CustomEvent(type, { detail }));

// only write textContent when the text changed (saves DOM work at 15-30 updates/s)
const cache = new Map();
export function setText(id, text) {
  text = String(text);
  if (cache.get(id) === text) return;
  cache.set(id, text);
  $(id).textContent = text;
}

export const state = {
  max: null,          // server limit of the stick values (0..1)
  connected: false,   // gimbal connected
  att: null,          // [pan, tilt, roll] in degrees from telemetry
  attAt: 0,           // performance.now() at the last telemetry packet
  target: null,       // target on the map {pan, tilt}
  joy: { x: 0, y: 0 },
  joyDrag: false,
  keys: {},
  trackOn: false,
  trackCmd: null,     // {pan, tilt} in stick units while the tracker sees a face
};

export const store = {
  get: (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem(k, v); } catch {} },
};
