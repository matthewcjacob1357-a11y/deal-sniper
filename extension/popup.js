import { SERVER } from "./config.js";
import { cleanTitle, cleanUrl, guessCurrency } from "./listing.js";

const $ = (id) => document.getElementById(id);
const usd = (v) => (v < 0 ? "-$" : "$") + Math.abs(Math.round(v)).toLocaleString("en-US");
let tab = {};

function el(tag, text, cls) {      // text only, never HTML: titles come from marketplace pages
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function link(text, path) {
  const a = el("a", text);
  a.href = SERVER + path;
  a.target = "_blank";
  return a;
}

function status(text, err = false) {
  $("status").textContent = text;
  $("status").className = err ? "err" : "";
  $("status").hidden = !text;
}

function show(r) {
  const box = $("result"), m = r.math || {};
  box.replaceChildren();
  box.className = r.code;
  box.append(el("h1", r.headline));
  if (m.market) {
    box.append(el("p", r.comps ? `Based on ${r.comps} listings for this kind of item.` : "Based on the market price set in your watch.", "sum"));
    const dl = el("dl"), row = (k, v, c) => dl.append(el("dt", k, c), el("dd", v, c));
    row("Expected sale price", usd(m.market));
    row("Asking price" + (r.asked.currency === "USD" ? "" : " in USD"), usd(-r.price));
    const ship = m.cost - r.price - m.import_cost;
    if (ship >= 0.5) row("Shipping to you", usd(-ship));
    if (m.import_cost) row("Import shipping and duty", usd(-m.import_cost));
    row(`${r.sell_on} fees`, usd(-m.fees));
    if (m.ship_out) row("Shipping to your buyer", usd(-m.ship_out));
    row(m.net_profit < 0 ? "Loss if you resell" : "Profit if you resell", usd(m.net_profit), "total");
    row("Deal score", `${Math.round(m.score)} / 100`);
    box.append(dl);
  } else if (r.code === "unknown") {
    box.append(el("p", "Deal Sniper hasn't seen enough of this item to price it. Search for it, or add a watch to start collecting prices.", "sum"));
  }
  box.append(el("h2", `Authenticity: ${r.auth.verdict === "Verified Lead" ? "no warning signs found" : r.auth.verdict.replace(/^.*: /, "").toLowerCase()}`));
  const ul = el("ul");
  r.auth.reasons.forEach((x) => ul.append(el("li", x.label)));
  r.notes.forEach((x) => ul.append(el("li", x)));
  box.append(ul);
  const links = el("div", undefined, "links"), name = r.title_en || r.title;
  links.append(link("Search Deal Sniper", "/search?hint=" + encodeURIComponent(name.slice(0, 80))));
  links.append(r.watch ? link("Open watch", `/watch/${r.watch.id}`) : link("Add a watch", "/watches/new?name=" + encodeURIComponent(name.slice(0, 80))));
  box.append(links);
  box.hidden = false;
}

async function check(ev) {
  ev.preventDefault();
  $("go").disabled = true;
  $("result").hidden = true;
  status("Checking…");
  // The free server sleeps when idle and takes up to a minute to wake.
  const slow = setTimeout(() => status("Waking the server up. This can take a minute…"), 5000);
  try {
    const res = await fetch(SERVER + "/api/appraise", {
      method: "POST", credentials: "omit", headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(120000),
      body: JSON.stringify({ title: $("title").value, price: $("price").value, currency: $("currency").value,
        condition: $("condition").value, shipping: $("shipping").value.trim(), url: cleanUrl(tab.url) }),
    });
    const body = await res.json().catch(() => null);
    if (!res.ok || !body) throw new Error(body?.error || "Deal Sniper had a problem. Please try again in a minute.");
    status("");
    show(body);
  } catch (e) {
    const net = e.name === "TimeoutError" || e instanceof TypeError;
    status(net ? "Couldn't reach Deal Sniper. Check your connection and try again." : e.message, true);
  } finally {
    clearTimeout(slow);
    $("go").disabled = false;
  }
}

$("form").addEventListener("submit", check);
[tab = {}] = await chrome.tabs.query({ active: true, currentWindow: true });
if (cleanUrl(tab.url)) $("title").value = cleanTitle(tab.title);
$("currency").value = guessCurrency(tab.url);
$(($("title").value) ? "price" : "title").focus();
