// WebSocket zum Server: Befehle senden, Zustand empfangen, Live-Reload bei Dateiaenderungen.
import { state, emit, setText, $ } from "./state.js";

let ws = null;
export const ready = () => !!ws && ws.readyState === 1;
export const send = obj => { if (ready()) ws.send(JSON.stringify(obj)); };

function onState(m) {
  if ("max" in m && m.max !== state.max) { state.max = m.max; setText("max", m.max); emit("max", m.max); }
  if ("connected" in m) { state.connected = m.connected; $("dot").className = "dot" + (m.connected ? " ok" : ""); }
  if ("status" in m) setText("st", m.status);
  if ("last_action" in m && m.last_action) setText("act", m.last_action);
  if ("cam" in m && m.cam) setText("cam", "Kamera-Status: Aufnahme " + (m.cam.rec === 2 ? "läuft" : "aus (Byte " + m.cam.rec + ")") +
    " · Feld 0x" + m.cam.field.toString(16).padStart(4, "0"));
  if ("att" in m && m.att) { state.att = m.att; state.attAt = performance.now(); emit("att", m.att); }
}

function onReload(m) {
  if (m.kind === "css") {   // nur Stylesheets austauschen, Zustand (Kamera, Tracker) bleibt
    for (const l of document.querySelectorAll('link[rel="stylesheet"]')) {
      const u = new URL(l.href); u.searchParams.set("v", Date.now()); l.href = u.toString();
    }
  } else {
    location.reload();
  }
}

export function connect() {
  ws = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
  ws.onopen = () => emit("open");
  ws.onclose = () => { $("dot").className = "dot"; setText("st", "Server getrennt - neuer Versuch ..."); setTimeout(connect, 1000); };
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.t === "state") onState(m);
    else if (m.t === "stats") { setText("raw", m.sticks.join(" / ")); setText("tx", m.tx); setText("rx", m.rx); }
    else if (m.t === "reload") onReload(m);
  };
}
