// Handsteuerung: Joystick (Pan/Tilt), Roll-Regler, Tasten, STOPP und der Herzschlag fuer den Server-Deadman.
import { $, state, on, emit, setText } from "./state.js";
import { send, ready } from "./net.js";

const AX = ["pan", "tilt", "roll"];
const KEYS = { ArrowRight: 1, ArrowLeft: 1, ArrowUp: 1, ArrowDown: 1, a: 1, d: 1 };
let lastSent = 0;

// Soll-Werte in Stickeinheiten (+-max): Tasten > Joystick > Tracker
export function vals() {
  const max = state.max, k = state.keys, j = state.joy;
  const v = { roll: parseFloat($("roll").value) || 0, pan: j.x * (max || 0), tilt: j.y * (max || 0) };
  if (state.trackCmd && !state.joyDrag && !j.x && !j.y && !Object.keys(k).length) {
    v.pan = state.trackCmd.pan; v.tilt = state.trackCmd.tilt;
  }
  if (max === null) return v;
  if (k.ArrowRight) v.pan = max; if (k.ArrowLeft) v.pan = -max;
  if (k.ArrowUp) v.tilt = max; if (k.ArrowDown) v.tilt = -max;
  if (k.d) v.roll = max; if (k.a) v.roll = -max;
  return v;
}

export function sendControl(force) {
  if (!ready()) return;
  const now = performance.now();
  if (!force && now - lastSent < 30) return;
  lastSent = now;
  const v = vals();
  send(v);
  for (const a of AX) setText("v-" + a, v[a].toFixed(2));
}

const joyEl = $("joy"), knob = $("knob");
function joyDraw() { knob.style.left = (37 + state.joy.x * 37) + "%"; knob.style.top = (37 - state.joy.y * 37) + "%"; }
function joyReset() { state.joy.x = 0; state.joy.y = 0; joyDraw(); }
function joyMove(e) {
  const r = joyEl.getBoundingClientRect();
  let x = ((e.clientX - r.left) / r.width - 0.5) * 2 / 0.74, y = -((e.clientY - r.top) / r.height - 0.5) * 2 / 0.74;
  const n = Math.hypot(x, y); if (n > 1) { x /= n; y /= n; }
  state.joy.x = Math.round(x * 100) / 100; state.joy.y = Math.round(y * 100) / 100;
  joyDraw(); sendControl(false);
}

// Alles auf Null, Tracker aus, Server stoppt sofort
export function zero() {
  $("roll").value = 0; joyReset(); state.keys = {};
  emit("zero");
  send({ stop: true });
  sendControl(true);
}

export function initControls() {
  on("max", m => { $("roll").min = -m; $("roll").max = m; });
  on("open", () => sendControl(true));
  on("control-dirty", () => sendControl(false));

  const roll = $("roll");
  roll.addEventListener("input", () => sendControl(false));
  roll.addEventListener("change", () => { if ($("spring").checked) roll.value = 0; sendControl(true); });

  joyEl.addEventListener("pointerdown", e => {
    state.joyDrag = true; try { joyEl.setPointerCapture(e.pointerId); } catch {}
    joyEl.style.cursor = "grabbing"; joyMove(e);
  });
  joyEl.addEventListener("pointermove", e => { if (state.joyDrag) joyMove(e); });
  const end = () => { state.joyDrag = false; joyEl.style.cursor = "grab"; joyReset(); sendControl(true); };
  joyEl.addEventListener("pointerup", end); joyEl.addEventListener("pointercancel", end);

  $("stop").onclick = zero;
  addEventListener("keydown", e => {
    if (e.code === "Space") { e.preventDefault(); zero(); return; }
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (KEYS[k]) { e.preventDefault(); if (!state.keys[k]) { state.keys[k] = true; sendControl(true); } }
  });
  addEventListener("keyup", e => {
    const k = e.key.length === 1 ? e.key.toLowerCase() : e.key;
    if (KEYS[k]) { delete state.keys[k]; sendControl(true); }
  });
  // Fokus weg: Handsteuerung stoppen, ein laufender Tracker darf weiterlaufen
  addEventListener("blur", () => {
    if (state.trackOn) { $("roll").value = 0; joyReset(); state.keys = {}; state.joyDrag = false; sendControl(true); }
    else zero();
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) zero(); });
  setInterval(() => sendControl(true), 100);   // Herzschlag fuer den Deadman (Server: 0,5 s)
}
