// 2D map (x = pan -180..180, y = tilt +60 at the top .. -60 at the bottom) and "Move to absolute position".
import { $, state, on, setText, store } from "./state.js";
import { send } from "./net.js";

const PAN_MAX = 180, TILT_MAX = 60;
const cv = $("map"), cx = cv.getContext("2d");
let dirty = true;
const requestDraw = () => { dirty = true; };

const toXY = (pan, tilt) => [(pan + PAN_MAX) / (2 * PAN_MAX) * cv.width, (TILT_MAX - tilt) / (2 * TILT_MAX) * cv.height];
function fromEvent(e) {
  const r = cv.getBoundingClientRect();
  const x = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width)), y = Math.min(1, Math.max(0, (e.clientY - r.top) / r.height));
  return { pan: Math.round(x * 2 * PAN_MAX - PAN_MAX), tilt: Math.round(TILT_MAX - y * 2 * TILT_MAX) };
}

function draw() {
  const css = getComputedStyle(document.documentElement);
  const mute = css.getPropertyValue("--mute"), ok = css.getPropertyValue("--ok"), acc = css.getPropertyValue("--acc");
  cx.clearRect(0, 0, cv.width, cv.height);
  cx.lineWidth = 1; cx.font = "22px system-ui"; cx.fillStyle = mute; cx.strokeStyle = mute;
  for (let p = -PAN_MAX; p <= PAN_MAX; p += 45) {
    const [x] = toXY(p, 0); cx.globalAlpha = p === 0 ? 0.7 : 0.25; cx.beginPath(); cx.moveTo(x, 0); cx.lineTo(x, cv.height); cx.stroke();
    cx.globalAlpha = 0.9; cx.textAlign = p <= -PAN_MAX ? "left" : (p >= PAN_MAX ? "right" : "center"); cx.fillText(p + "°", x, cv.height - 6);
  }
  for (let t = -TILT_MAX; t <= TILT_MAX; t += 30) {
    const [, y] = toXY(0, t); cx.globalAlpha = t === 0 ? 0.7 : 0.25; cx.beginPath(); cx.moveTo(0, y); cx.lineTo(cv.width, y); cx.stroke();
    cx.globalAlpha = 0.9; cx.textAlign = "left"; cx.fillText(t + "°", 6, y - 6);
  }
  cx.globalAlpha = 1;
  if (state.target) { const [x, y] = toXY(state.target.pan, state.target.tilt); cx.strokeStyle = acc; cx.lineWidth = 4; cx.beginPath(); cx.arc(x, y, 16, 0, 7); cx.stroke(); }
  if (state.att) {
    const [x, y] = toXY(Math.max(-PAN_MAX, Math.min(PAN_MAX, state.att[0])), Math.max(-TILT_MAX, Math.min(TILT_MAX, state.att[1])));
    cx.fillStyle = ok; cx.beginPath(); cx.arc(x, y, 11, 0, 7); cx.fill();
  }
}

const num = (id, d = 0) => parseFloat($(id).value) || d;
function goto(pan, tilt, roll, time) { send({ goto: { pan, tilt, roll, time: time || 2 } }); }

export function initMap() {
  // draw only on change and at most once per screen frame
  (function frame() { if (dirty) { dirty = false; draw(); } requestAnimationFrame(frame); })();
  on("att", att => {
    ["pan", "tilt", "roll"].forEach((k, i) => setText("a-" + k, att[i].toFixed(1)));
    requestDraw();
  });
  setInterval(() => { if (state.att) setText("age", ((performance.now() - state.attAt) / 1000).toFixed(1) + " s ago"); }, 500);
  matchMedia("(prefers-color-scheme: light)").addEventListener?.("change", requestDraw);

  $("g-time").value = store.get("goto-time", "2");
  $("g-time").addEventListener("change", () => store.set("goto-time", $("g-time").value));

  cv.addEventListener("click", e => {
    const t = fromEvent(e); state.target = t;
    $("g-pan").value = t.pan; $("g-tilt").value = t.tilt;
    const roll = state.att ? state.att[2] : 0; $("g-roll").value = roll.toFixed(1);
    requestDraw();
    goto(t.pan, t.tilt, roll, num("g-time", 2));
  });
  cv.addEventListener("mousemove", e => { const t = fromEvent(e); setText("m-pos", "Pan " + t.pan + "° / Tilt " + t.tilt + "°"); });
  cv.addEventListener("mouseleave", () => setText("m-pos", ""));

  $("g-go").onclick = () => {
    state.target = { pan: num("g-pan"), tilt: num("g-tilt") }; requestDraw();
    goto(num("g-pan"), num("g-tilt"), num("g-roll"), num("g-time", 2));
  };
  $("g-take").onclick = () => { if (!state.att) return; ["pan", "tilt", "roll"].forEach((k, i) => { $("g-" + k).value = state.att[i].toFixed(1); }); };
}
