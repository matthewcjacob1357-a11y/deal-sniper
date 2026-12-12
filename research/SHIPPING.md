# Shipping predictor: sources and assumptions (checked 2026-12-12)

The predictor lives in `dealsniper/shipping.py`. Everything is static data; no paid APIs, no network calls.

## Japan (Yahoo! Auctions JP, Rakuma) via Buyee + Japan Post EMS
- Buyee (Yahoo's official partner): JPY 500 service fee per order since 2026-04-01 (was 300); Lite plan JPY 0;
  consolidation free since 2022-12-21; domestic seller->warehouse shipping typically JPY 150-1,500.
  Sources: furima-hunter.com/en/blog/buyee-fees-and-plans-2026 (2026-11-13), japanproxy.kakuni-lab.com/buyee-fees (2026-10-06).
- Japan Post EMS zone 4 (USA) full table: post.japanpost.jp/int/charge/list/ems4_en.html.
  Zones 1/2/3/5 anchors (0.5/1/2/5/10 kg): jeprajp.com/2026/10/09/ems-rates-from-japan. EMS is billed on actual
  weight, rounded up to the next step (100 g to 1 kg, 250 g to 2 kg, 500 g to 6 kg, then 1 kg).
- 2027-02-01 revision (zones 1/3/4, 1 kg steps up to 6 kg): leap.site/en/ec-guide/cross-border/japan-post-international-rate-revision-2027.
  Zones 2 and 5 were not published there: modelled as 2026 +25%.

## Korea (Bunjang Global) via its warehouse partners + Korea Post
- Bunjang Global checkout = item + Korean domestic shipping; Delivered Korea / Paysable / Kfriday then quote
  international shipping on max(actual, volumetric) weight (globalbunjang.com blog, 2026-10-23). No public partner table.
- Korea Post K-Packet (<= 2 kg) official table: kpds.koreapost.go.kr/eng/subIndex/4410.do.
- Korea Post EMS goods 2026-07-01 (2 kg and 5 kg): seoulwindow.com/en/guides/korea-ship-shopping-home-ems-post;
  lighter steps = the older official KPDS table (4413) scaled by the 2026/old ratio at 2 kg.
- Volumetric divisor 6000; forwarding fee ~KRW 5,000 (dahaedream.com); domestic ~KRW 4,000.

## Destination duty / tax
- US: de minimis suspended for all countries since 2025-08-29; JP/KR apparel ~12% MFN + 0.5% S301 (calcmytariff.com,
  2026-12). The watch's "Import duty %" (default 15%) is used for its flips.
- EU: EUR 3 per-item customs duty on parcels under EUR 150 from 2026-07-01 (trade.ec.europa.eu); VAT per country.
- UK VAT 20%, duty above GBP 135; CA 18% apparel duty + GST 5%; AU/NZ/SG GST collected at checkout; others approximate.

## Parcel estimate
Garment type from the title (English via taxonomy.find_category, then Japanese/Korean keywords) -> typical packed
weight and box size (`WEIGHTS`, `GROUPS`). Falls back to the watch niche, then 0.8 kg + packaging.
