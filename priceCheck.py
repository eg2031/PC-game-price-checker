import sys
from dataclasses import dataclass
import requests

COUNTRY = "GB"
CURRENCY = "GBP"
SYMBOL = "\u00A3"
TIMEOUT = 10
HEADERS = {"User-Agent": "PriceCheck/1.0"}
CHEAPSHARK_API_URL = "https://www.cheapshark.com/api/1.0"

@dataclass
class Price:
    store: str
    game: str
    title: str
    price: float
    currency: str
    url: str

def get_json(url, **params):
    response = requests.get(url, params=params, headers=HEADERS, timeout=TIMEOUT)
    response.raise_for_status()
    return response.json()

#PROVIDERS#
def steam(game):
    data=get_json("https://store.steampowered.com/api/storesearch/", 
    term=game, cc="COUNTRY.lower()", l="en")

    for item in data.get("items", []):
        price = item.get("price")
        if price:
            return [Price(
                store="Steam",
                title=item.get("name"),
                price=price.get("final") / 100,
                currency=price.get("currency",CURRENCY),
                url=f"https://store.steampowered.com/app/{item.get('id')}"
            )]
    return []

def gog(game):
    data = get_json(
        "https://catalog.gog.com/v1/catalog",
        query=f"like:{game}",
        order="desc:score",
        productType="in:game,pack",
        countryCode=COUNTRY,
        locale="en-GB",
        currencyCode=CURRENCY,
        limit=5,
    )
    for p in data.get("products", []):
        money = (p.get("price") or {}).get("finalMoney") or {}
        if money.get("amount") is not None:
            return [Price(
                store="GOG",
                title=p.get("title"),
                price=float(money.get("amount")),
                currency=money.get("currency", CURRENCY),
                url=f"https://www.gog.com/game/{p.get('slug', '')}",
            )]
    return []

PROVIDERS = [steam, gog]

def collect_prices(game):
    best = {}
    for provider in PROVIDERS:
        try:
            for p in provider(game):
                if p.currency != CURRENCY:
                    print(f" !!! skipping {p.store}: price is in {p.currency}, not {CURRENCY}", file=sys.stderr)
                    continue
                key = p.store.casefold()
                if key not in best or p.price < best[key].price:
                    best[key] = p
        except Exception as e:
            print(f" !!! {provider.__name__} failed: {e}", file=sys.stderr)
    return sorted(best.values(), key=lambda p: p.price)

def main():
    game = " ".join(sys.argv[1:]) or input("Enter game name: ").strip()
    if not game:
        sys.exit("No game name provided.")
    prices = collect_prices(game)
    if not prices:
        print(f"No prices found for '{game}'.")
        return
    print(f"{'Store':<20} {'Price':>10} Matched title")
    print("-" * 70)
    for p in prices:
        print(f"{p.store:<20} {SYMBOL}{p.price:>9.2f} {p.title}")
    
    cheapest = prices [0]
    print(f"\nCheapest option: {cheapest.store} - {SYMBOL}{cheapest.price:.2f}")
    print(f"Link: {cheapest.url}")
    #print("\nCheck the matched titles above: fuzzy search can pick a DLC or a different edition.")

if __name__ == "__main__":
    main()