// What the popup can work out from the tab's title and address alone. The page itself is never read: several
// marketplaces' terms ban third-party tools from doing that (research/EXTENSION_TERMS.md).

const SITES = "Grailed|Poshmark|eBay|Depop|Mercari|Vinted|The ?RealReal|Vestiaire Collective|Yahoo!? ?(?:Auctions|オークション)?|ヤフオク!?|" +
  "メルカリ|ラクマ|Rakuma|Bunjang(?: Global)?(?: Shop)?|2nd STREET(?: USA)?|VSP Consignment|Etsy|Kindal";
const TAIL = new RegExp(`\\s*(?:[|\\-–—•·:]|\\bon\\b|\\bat\\b)\\s*(?:${SITES})\\b.*$`, "i");

/** "(2) Rick Owens Geobasket | Grailed" -> "Rick Owens Geobasket" */
export function cleanTitle(title) {
  let t = (title || "").replace(/\s+/g, " ").trim().replace(/^\(\d+\+?\)\s*/, "");
  t = t.replace(TAIL, "").replace(/\s+for sale(?: online)?$/i, "").trim();
  return t.slice(0, 200);
}

const CURRENCY = [[/(^|\.)(vinted|ebay|depop)\.co\.uk$/, "GBP"], [/(^|\.)(vinted|ebay)\.(fr|de|it|es|nl|be|at|ie|fi|pt)$/, "EUR"],
  [/\.co\.jp$|(^|\.)fril\.jp$|(^|\.)jp\.mercari\.com$|(^|\.)trefac\.jp$/, "JPY"], [/(^|\.)ebay\.ca$/, "CAD"], [/(^|\.)ebay\.com\.au$/, "AUD"]];

export function guessCurrency(url) {
  let host = "";
  try { host = new URL(url).hostname; } catch { /* not a web page */ }
  return (CURRENCY.find(([rx]) => rx.test(host)) || [0, "USD"])[1];
}

/** Address without query or fragment, which can carry tracking or account details. "" for non-web pages. */
export function cleanUrl(url) {
  try {
    const u = new URL(url);
    return /^https?:$/.test(u.protocol) ? u.origin + u.pathname : "";
  } catch { return ""; }
}
