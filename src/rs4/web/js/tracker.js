// Face tracker: MediaPipe FaceDetector in the browser, P controller on the offset of the face centre from the image centre.
// Library and model are loaded from a CDN the first time it is switched on (nothing in the repo).
import { $, state, on, emit, setText, store } from "./state.js";
import { video, hasVideo } from "./camera.js";

const MP = "https://cdn.jsdelivr.net/npm/@mediapipe/tasks-vision@0.10.14";
const MODEL = "https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite";
const MIN_PAN = 0.12, MIN_TILT = 0.3, LOST_S = 1.0;   // start thresholds of the axes (on the device: tilt starts at about 0.3)
const MIN_DT = 50;                                    // at most ~20 detections per second

const ovl = $("ovl"), octx = ovl.getContext("2d");
let detector = null, running = false, gen = 0, lastFace = 0, lastRun = 0, center = null;

async function load() {
  if (detector) return true;
  setText("trk-st", "loading detection ...");
  try {
    const v = await import(MP + "/vision_bundle.mjs");
    const fs = await v.FilesetResolver.forVisionTasks(MP + "/wasm");
    detector = await v.FaceDetector.createFromOptions(fs, { baseOptions: { modelAssetPath: MODEL, delegate: "CPU" }, runningMode: "VIDEO" });
    return true;
  } catch (err) { setText("trk-st", "Error while loading: " + (err.message || err)); return false; }
}

function stop() {
  running = false; state.trackOn = false; state.trackCmd = null; center = null;
  octx.clearRect(0, 0, ovl.width, ovl.height);
  $("trk-on").checked = false; setText("trk-st", "off");
}

function axisOut(e, dz, gain, floor) {
  const a = Math.abs(e); if (a < dz) return 0;
  const u = Math.min(1, (a - dz) / (1 - dz) * gain * 2);
  return Math.sign(e) * (floor + Math.max(0, (state.max || 0.5) - floor) * u);
}

function step() {
  if (!hasVideo()) return;
  const W = video.videoWidth, H = video.videoHeight;
  if (ovl.width !== W || ovl.height !== H) { ovl.width = W; ovl.height = H; }
  octx.clearRect(0, 0, W, H);
  octx.strokeStyle = "#ffffff88"; octx.lineWidth = 2; octx.beginPath();
  octx.moveTo(W / 2 - 20, H / 2); octx.lineTo(W / 2 + 20, H / 2); octx.moveTo(W / 2, H / 2 - 20); octx.lineTo(W / 2, H / 2 + 20); octx.stroke();

  let best = null;
  try { for (const d of detector.detectForVideo(video, performance.now()).detections) { const b = d.boundingBox; if (!best || b.width * b.height > best.width * best.height) best = b; } } catch {}
  const now = performance.now() / 1000;
  if (best) {
    lastFace = now;
    const cx = best.originX + best.width / 2, cy = best.originY + best.height / 2;
    center = center ? { x: center.x * 0.5 + cx * 0.5, y: center.y * 0.5 + cy * 0.5 } : { x: cx, y: cy };   // light smoothing
    octx.strokeStyle = "#3ecf8e"; octx.lineWidth = 4; octx.strokeRect(best.originX, best.originY, best.width, best.height);
    octx.fillStyle = "#3ecf8e"; octx.beginPath(); octx.arc(center.x, center.y, 8, 0, 7); octx.fill();
    const ex = (center.x / W - 0.5) * 2, ey = (0.5 - center.y / H) * 2;      // right + / up +
    const dz = parseFloat($("trk-dz").value), gain = parseFloat($("trk-gain").value);
    state.trackCmd = { pan: axisOut(ex, dz, gain, MIN_PAN), tilt: $("trk-tilt").checked ? axisOut(ey, dz * 1.5, gain * 0.7, MIN_TILT) : 0 };
    setText("trk-st", "face, offset " + ex.toFixed(2) + " / " + ey.toFixed(2));
  } else if (now - lastFace > LOST_S) { state.trackCmd = null; center = null; setText("trk-st", "no face"); }
  else state.trackCmd = { pan: 0, tilt: 0 };
  emit("control-dirty");
}

// Clock: tied to the video frames (no polling), else a timer
function loop(g) {
  if (!running || g !== gen) return;   // stale loop (after off/on) ends itself
  const t = performance.now();
  if (t - lastRun >= MIN_DT) { lastRun = t; step(); }
  if ("requestVideoFrameCallback" in video) video.requestVideoFrameCallback(() => loop(g)); else setTimeout(() => loop(g), MIN_DT);
}

export function initTracker() {
  for (const id of ["trk-gain", "trk-dz"]) {
    $(id).value = store.get(id, $(id).value);
    $(id).addEventListener("input", () => store.set(id, $(id).value));
  }
  $("trk-tilt").checked = store.get("trk-tilt", "1") === "1";
  $("trk-tilt").addEventListener("change", () => store.set("trk-tilt", $("trk-tilt").checked ? "1" : "0"));

  on("zero", stop);   // STOP, space bar, tab hidden: tracker off
  $("trk-on").onchange = async () => {
    if (!$("trk-on").checked) { stop(); emit("control-dirty"); return; }
    if (!video.srcObject) { $("trk-on").checked = false; setText("trk-st", "start the camera image first"); return; }
    if (!(await load())) { $("trk-on").checked = false; return; }
    setText("trk-st", "looking for a face ..."); lastFace = 0; state.trackOn = true;
    if (!running) { running = true; loop(++gen); }
  };
}
