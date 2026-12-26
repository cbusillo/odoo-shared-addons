import { PASS_KEY, reviewStorage, urlOnOrigin } from "./src/js/review_urls.js";

const fragment = new URLSearchParams(window.location.hash.slice(1));
window.history.replaceState(null, "", window.location.pathname);
const pass = fragment.get("pass");
if (pass) {
    reviewStorage(PASS_KEY, pass);
}
const destination = urlOnOrigin(fragment.get("to"), window.location.origin);
window.location.replace(destination || "/odoo");
