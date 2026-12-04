// Einstieg: Module verdrahten und Verbindung zum Server aufbauen.
import { connect } from "./net.js";
import { initControls } from "./controls.js";
import { initActions } from "./actions.js";
import { initMap } from "./map.js";
import { initCamera } from "./camera.js";
import { initTracker } from "./tracker.js";

initControls();
initActions();
initMap();
initCamera();
initTracker();
connect();
