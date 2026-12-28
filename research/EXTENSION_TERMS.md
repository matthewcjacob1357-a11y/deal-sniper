# What marketplaces' terms say about browser extensions (read 2026-12-28)

Question: may a personal extension read the listing page its user already has open? This is a plain reading of the
published terms, not legal advice.

| Marketplace | Wording | Reading the page? |
|---|---|---|
| [Grailed](https://www.grailed.com/about/terms) (27 Jan 2026) | No "applications, browser extensions, plugins, or third-party tools that interact with our Services without our prior written consent" | Not allowed |
| [Vestiaire Collective](https://faq.vestiairecollective.com/hc/en-us/articles/8996751206929-Website-Terms-of-Use) (11 Nov 2026) | No "third-party applications that interact with the Web Site" without written consent | Not allowed |
| [Vinted](https://www.vinted.co.uk/terms-and-conditions) (8 Oct 2026) | No "external software tools" unless Vinted allows them | Not allowed |
| [Depop US](https://depophelp.zendesk.com/hc/en-gb/articles/360001773148) (from 1 Jan 2027) | No "bots or other third-party software on the Service" | Not allowed |
| [Poshmark](https://poshmark.com/terms) | No "technology, software or automated systems to collect any information" | Not allowed |
| [eBay](https://www.ebay.com/help/policies/member-behaviour-policies/user-agreement?id=4259) (28 Jun 2026) | No "data gathering and extraction tools, or other automated means"; extensions aren't named | Unclear |
| [The RealReal](https://www.therealreal.com/terms), [Mercari US](https://www.mercari.com/help_center/article/341) | Pages wouldn't load for us | Not checked |

## What the extension does because of this
* It never reads or changes a marketplace page. It has no content scripts and no `scripting` permission.
* When clicked, it gets the tab's title and address from the browser (`activeTab`). The user types the price.
* Nothing is sent until **Check this deal** is pressed, and then only to the Deal Sniper server.
* Neither the extension nor `/api/appraise` makes any request to the marketplace.

## Also affects the scrapers
The same Grailed terms ban using "any robot, spider, scraper, crawler" to collect listings, and Poshmark's ban collecting
information with software. Deal Sniper's Grailed and Poshmark sources follow robots.txt, but the terms are stricter.
