// Camera image: the camera (e.g. Sony ILCE-6700 in USB streaming mode) shows up as a webcam (UVC).
import { $, setText, store } from "./state.js";

export const video = $("vid");
const sel = $("cam-sel");
const res = { width: { ideal: 1920 }, height: { ideal: 1080 } };

async function list() {
  const devs = (await navigator.mediaDevices.enumerateDevices()).filter(d => d.kind === "videoinput");
  sel.innerHTML = "";
  for (const d of devs) { const o = document.createElement("option"); o.value = d.deviceId; o.textContent = d.label || "Camera"; sel.appendChild(o); }
  const pick = devs.find(d => d.deviceId === store.get("cam")) || devs.find(d => /ILCE|Sony|UVC/i.test(d.label));
  if (pick) sel.value = pick.deviceId;
}

async function start() {
  if (!navigator.mediaDevices || !window.isSecureContext) {
    setText("cam-st", "No camera access on " + location.host + " (not a secure context). Please open http://localhost:" + location.port); return;
  }
  setText("cam-st", "Asking for the camera ... (allow the browser prompt)");
  try {
    if (video.srcObject) video.srcObject.getTracks().forEach(t => t.stop());
    const first = !sel.value;
    video.srcObject = await navigator.mediaDevices.getUserMedia({ video: first ? res : { deviceId: { exact: sel.value }, ...res } });
    video.play().catch(() => {});
    await list();
    const track = video.srcObject.getVideoTracks()[0], id = track.getSettings().deviceId;
    // On first start switch to the Sony if present (names are only known after permission)
    const want = [...sel.options].find(o => /ILCE|Sony/i.test(o.textContent));
    if (first && want && want.value !== id) { sel.value = want.value; return start(); }
    sel.value = id; store.set("cam", id); store.set("camOn", "1");
    const st = track.getSettings();
    setText("cam-st", st.width + "x" + st.height + (st.frameRate ? " @" + Math.round(st.frameRate) : ""));
    $("cam-go").textContent = "Reconnect";
  } catch (err) {
    setText("cam-st", err.name === "NotAllowedError" ? "Access denied - allow the camera in the browser" : "Error: " + (err.name || err));
  }
}

export const hasVideo = () => !!video.srcObject && video.readyState >= 2 && video.videoWidth > 0;

export function initCamera() {
  $("cam-go").onclick = start;
  sel.onchange = start;
  if (store.get("camOn")) start();
}
