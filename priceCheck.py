import json
import re
import sys
from dataclasses import dataclass
import requests

COUNTRY = "GB"
CURRENCY = "GBP"
SYMBOL = "\u00A3"
TIMEOUT = 10
MAX_PER_STORE = 8  # how many search results to keep from each store
HEADERS = {"User-Agent": "PriceCheck/1.0"}


@dataclass
class Price:
    store: str
    title: str
    price: float
    currency: str
    url: str
    is_dlc: bool = False


def get_json(url, **params):
    response = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()


# PROVIDERS: each returns a list of every priced match it finds (not just the first)

def steam(game):
    data = get_json(
        "https://store.steampowered.com/api/storesearch/",
        term=game, cc=COUNTRY.lower(), l="en",
    )
    # Priced games/DLC only (skip packages and anything free or unreleased)
    items = [i for i in data.get("items", []) if i.get("price") and i.get("type") != "sub"]
    if not items:
        return []

    # The main game: exact title match if there is one, otherwise the top result
    wanted = normalise(game)
    base = next((i for i in items if normalise(i.get("name") or "") == wanted), items[0])
    base_title = normalise(base.get("name") or "")

    # Keep only the main game and DLC that Steam lists as belonging to it
    try:
        dlc_ids = steam_dlc_ids(base["id"])
    except Exception as e:
        print(f" !!! steam DLC lookup failed: {e}", file=sys.stderr)
        dlc_ids = set()

    results = []
    for item in items:
        if item["id"] == base["id"] or item["id"] in dlc_ids:
            price = item["price"]
            results.append(Price(
                store="Steam",
                title=item.get("name"),
                price=price.get("final") / 100,
                currency=price.get("currency", CURRENCY),
                url=f"https://store.steampowered.com/app/{item['id']}",
                is_dlc=item["id"] != base["id"],
            ))

    # Editions/bundles (e.g. "Ultimate Edition") listed on the MAIN game's page only.
    # Bundles that only appear on other products' pages (like a DLC's page) are ignored.
    try:
        results += [
            e for e in steam_editions([base["id"]])
            if normalise(e.title).startswith(base_title)  # skip bundles named after other games
        ]
    except Exception as e:
        print(f" !!! steam bundle/edition lookup failed: {e}", file=sys.stderr)
    return results


def steam_dlc_ids(app_id):
    """IDs of the DLC that Steam lists for this game."""
    data = get_json(
        "https://store.steampowered.com/api/appdetails",
        appids=app_id, cc=COUNTRY.lower(),
    )
    info = data.get(str(app_id)) or {}
    if not info.get("success"):
        raise ValueError("Steam returned no details for the main game")
    return {int(d) for d in (info.get("data") or {}).get("dlc", [])}


def steam_editions(app_ids):
    """Find bundles/editions listed on each game's store page (e.g. Ultimate Edition)."""
    if not app_ids:
        return []
    payload = {
        "ids": [{"appid": i} for i in app_ids],
        "context": {"language": "english", "country_code": COUNTRY},
        "data_request": {"include_all_purchase_options": True},
    }
    data = get_json(
        "https://api.steampowered.com/IStoreBrowseService/GetItems/v1",
        input_json=json.dumps(payload),
    )
    editions = []
    for item in data.get("response", {}).get("store_items", []):
        app_name = normalise(item.get("name") or "")
        for opt in item.get("purchase_options", []):
            name = re.sub(r"^buy\s+", "", opt.get("purchase_option_name") or "", flags=re.I)
            cents = opt.get("final_price_in_cents")
            if not name or cents is None or normalise(name) == app_name:
                continue  # skip unpriced options and the plain game we already have
            if SYMBOL not in (opt.get("formatted_final_price") or SYMBOL):
                continue  # not a GBP price
            if opt.get("bundleid"):
                url = f"https://store.steampowered.com/bundle/{opt['bundleid']}"
            else:
                url = f"https://store.steampowered.com/sub/{opt.get('packageid')}"
            editions.append(Price(
                store="Steam",
                title=name,
                price=int(cents) / 100,
                currency=CURRENCY,
                url=url,
            ))
    return editions


def gog_search(game, product_types, is_dlc):
    data = get_json(
        "https://catalog.gog.com/v1/catalog",
        query=f"like:{game}",
        order="desc:score",
        productType=product_types,
        countryCode=COUNTRY,
        locale="en-GB",
        currencyCode=CURRENCY,
        limit=MAX_PER_STORE,
    )
    results = []
    for p in data.get("products", []):
        money = (p.get("price") or {}).get("finalMoney") or {}
        if money.get("amount") is None:
            continue
        results.append(Price(
            store="GOG",
            title=p.get("title"),
            price=float(money.get("amount")),
            currency=money.get("currency", CURRENCY),
            url=f"https://www.gog.com/game/{p.get('slug', '')}",
            is_dlc=is_dlc,
        ))
    return results


def gog(game):
    results = gog_search(game, "in:game,pack", is_dlc=False)
    if not results:
        return []

    # On GOG, DLC is a separate product type. Keep only DLC named after the main
    # game (the shortest game title found is treated as the main game's name).
    base_title = min((normalise(r.title) for r in results), key=len)
    try:
        dlc = gog_search(game, "in:dlc", is_dlc=True)
        results += [d for d in dlc if normalise(d.title).startswith(base_title)]
    except Exception as e:
        print(f" !!! gog DLC lookup failed: {e}", file=sys.stderr)
    return results


PROVIDERS = [steam, gog]


def collect_prices(game):
    found = []
    for provider in PROVIDERS:
        try:
            for p in provider(game):
                if p.currency != CURRENCY:
                    print(f" !!! skipping {p.store}: price is in {p.currency}, not {CURRENCY}", file=sys.stderr)
                    continue
                found.append(p)
        except Exception as e:
            print(f" !!! {provider.__name__} failed: {e}", file=sys.stderr)
    return found


# GROUPING / CHOOSING

def label(title, is_dlc):
    return f"{title} (DLC)" if is_dlc else title


def normalise(title):
    """'Cyberpunk 2077\u2122: Ultimate Edition' -> 'cyberpunk 2077 ultimate edition'"""
    title = re.sub(r"[\u2122\u00AE\u00A9]", "", title.lower())
    return " ".join(re.sub(r"[^a-z0-9]+", " ", title).split())


def group_by_title(prices):
    """Group results that have the same title, so one entry can show Steam and GOG prices."""
    groups = {}
    for p in prices:
        group = groups.setdefault(normalise(p.title), {})
        if p.store not in group or p.price < group[p.store].price:
            group[p.store] = p
    # Titles sold on more stores first, then shorter titles (usually the base game)
    return sorted(
        groups.values(),
        key=lambda g: (-len(g), len(next(iter(g.values())).title)),
    )


def choose_groups(groups):
    if len(groups) == 1:
        return groups

    print("\nMultiple versions found:\n")
    for i, group in enumerate(groups, 1):
        title = label(next(iter(group.values())).title, any(p.is_dlc for p in group.values()))
        stores = " | ".join(f"{s} {SYMBOL}{p.price:.2f}" for s, p in group.items())
        print(f"{i:>2}) {title}\n      {stores}")

    while True:
        raw = input("\nPick a number (or several to compare, e.g. 1,3): ").strip()
        try:
            picks = sorted({int(x) for x in raw.replace(" ", "").split(",") if x})
        except ValueError:
            picks = []
        if picks and all(1 <= n <= len(groups) for n in picks):
            return [groups[n - 1] for n in picks]
        print(f"Please enter numbers between 1 and {len(groups)}.")


def main():
    game = " ".join(sys.argv[1:]) or input("Enter game name: ").strip()
    if not game:
        sys.exit("No game name provided.")

    found = collect_prices(game)
    if not found:
        print(f"No prices found for '{game}'.")
        return

    chosen = choose_groups(group_by_title(found))
    prices = sorted((p for g in chosen for p in g.values()), key=lambda p: p.price)

    print(f"\n{'Store':<20} {'Price':>10} Matched title")
    print("-" * 70)
    for p in prices:
        print(f"{p.store:<20} {SYMBOL}{p.price:>9.2f} {label(p.title, p.is_dlc)}")

    cheapest = prices[0]
    print(f"\nCheapest option: {cheapest.store} - {SYMBOL}{cheapest.price:.2f}")
    print(f"Link: {cheapest.url}")


if __name__ == "__main__":
    main()