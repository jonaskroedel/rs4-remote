// Knoepfe fuer Center, Video, Foto und Push-Modus (data-a = Aktionsname, Whitelist im Server).
import { $ } from "./state.js";
import { send } from "./net.js";

export function initActions() {
  document.querySelectorAll(".act[data-a]").forEach(b => { b.onclick = () => send({ action: b.dataset.a }); });
}
