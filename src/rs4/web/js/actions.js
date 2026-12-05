// Buttons for center, video, photo and push mode (data-a = action name, whitelisted on the server).
import { $ } from "./state.js";
import { send } from "./net.js";

export function initActions() {
  document.querySelectorAll(".act[data-a]").forEach(b => { b.onclick = () => send({ action: b.dataset.a }); });
}
