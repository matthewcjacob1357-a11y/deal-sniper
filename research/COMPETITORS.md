# Competitor teardown: resale deal / flip monitors (researched 2026-12-11)

Scope narrowed by the owner to clothing / designer / streetwear.

| Tool | Marketplaces | Speed & channels | Price | How it finds "underpriced" |
|---|---|---|---|---|
| Swoopa | FB Marketplace (all plans); OfferUp, Craigslist, eBay, Nextdoor on Turbo/Nitro | Tiers named Basic/Fast/Instant, no minutes stated; app push + email. Reviews: alerts 10-30 min late | $47 / $144 / $352 per month (or $28-$199 with 6-12 month commitment) | "AI evaluator", market values; filters reported unreliable in App Store reviews |
| Flipify | FB, Craigslist, eBay, OfferUp, Mercari, Vinted, Kijiji, Gumtree | 1 min (premium) / 10 min (basic) watchlists; push/SMS | $9.99 / $29.99 / $69.99 per month, +$5-10 per extra watchlist | Max-price filter; "deal rating" vs eBay sold comps only on Plus+ |
| uBuyFirst | eBay only (desktop app) | Real-time; Telegram/Pushbullet only on Enterprise | Free basic; $24.99 Elite; $49.99 Enterprise; 1% fee for in-app buying | Keyword + item-specific filters, total price incl. shipping; no comp model |
| Gem | eBay, Etsy, Grailed, Poshmark, RealReal, Vestiaire, Depop + 700 vintage stores | Push or daily email for saved searches | Free (affiliate revenue) | None. Pure aggregation; no pricing intelligence |
| Copit | Grailed, Vinted, Vestiaire, Depop and others | "Seconds"; app notifications | €15/mo (3-day trial) | Keyword + max price, size/condition filters |
| Vinted bots (VINTI, Fyndit, Monitorius, SNYPD, Kops…) | Vinted (some Depop) | Discord webhook / Telegram / push | ~€8-€95 /mo; several need your Vinted login for autobuy | Mostly max-price; a few show "average market price"/margin on top tiers |
| Outpost / Crawlbench / FlipVista / CarSnipe | FB Marketplace (+OfferUp) | 1-15 min, Discord/Telegram/email | $9.99-$499/mo | Crawlbench: price check vs similar listings; others max-price |

## Biggest gaps (what Deal Sniper closes)
1. **Dumb max-price alerts.** Most tools alert on "under $X". Deal Sniper keeps a rolling comp pool per watch (median after Tukey-fence trimming, prefers the platform you will resell on, applies an asking→sold haircut) and scores discount, net profit after that platform's fees, and confidence.
2. **No fee / landed-cost math.** Only Flipify (paid tiers) shows a profit spread, and only vs eBay. Deal Sniper uses the real 2026 fee tables (Grailed 6%/9% + 3.49% + $0.49, eBay 13.6% + $0.40, Depop 3.3% + $0.45, Poshmark 20%, Mercari 10%) plus inbound/outbound shipping, and for Japan imports adds proxy fee + intl shipping + US duty.
3. **Noise floods: boxes, dust bags, laces, kids' sizes, WTB/ISO posts, flawed pairs.** Handled by title rules plus condition parsing ("heel drag", "stain" → Flawed, lower confidence).
4. **Fakes poison both alerts and the market price.** No competitor documents counterfeit handling beyond "AI scam filter". Live test found a Poshmark Alpha SV fake ring (one seller with 9 "NWT" copies at $250; 10+ sellers posting identical templated titles at $269-$290 vs ~$900 retail) that dragged the naive median to $275. Deal Sniper's cluster checks (bulk "new" stock per seller, same template across 3+ sellers, machine-generated titles, "new" under 35% of retail, rep slang like "ifykyk"/"1:1"/"batch") exclude them from comps and alerts, while still letting Margiela's real "Replica" line through.
5. **Single-marketplace silos and price.** Each tool covers one cluster (FB/local, eBay, or Vinted) and charges $10-$350/mo. Deal Sniper merges Grailed + Poshmark + Yahoo! Auctions Japan (arbitrage few US tools touch) + eBay (when API keys land), dedupes cross-posts, and costs $0.
