"""Step 1. Pull every Bellhaven location from the public website.

The directory is paginated, and at least one community is only linked from the
home page, so we collect community links from the home page, the About page and
every directory page, then read each community's own page for the details.
"""
import re
import requests
from bs4 import BeautifulSoup
from . import config

SEED_PAGES = ["/", "/about"]
MAX_PAGES = 50  # hard stop so a broken "next page" can never loop forever


def _get(path: str) -> BeautifulSoup:
    r = requests.get(config.SITE_BASE + path, timeout=30)
    r.raise_for_status()
    return BeautifulSoup(r.text, "html.parser")


def _community_links(soup: BeautifulSoup) -> list[str]:
    out = []
    for a in soup.select('a[href^="/communities/"]'):
        href = a["href"].split("?")[0]
        if href not in out:
            out.append(href)
    return out


def find_community_urls() -> tuple[list[str], dict]:
    """Return every community URL, plus notes about how they were found."""
    found: dict[str, str] = {}  # url -> where we first saw it
    for path in SEED_PAGES:
        for href in _community_links(_get(path)):
            found.setdefault(href, path)

    listed_count = None
    for page in range(1, MAX_PAGES + 1):
        path = f"/communities?page={page}"
        soup = _get(path)
        text = soup.get_text(" ")
        m = re.search(r"Page (\d+) of (\d+)", text)
        c = re.search(r"(\d+) communities listed", text)
        if c:
            listed_count = int(c.group(1))
        for href in _community_links(soup):
            found.setdefault(href, path)
        # Stop on the last page. (Asking for a page past the end just repeats the last one.)
        if not m or page >= int(m.group(2)):
            break

    directory = [u for u, src in found.items() if src.startswith("/communities")]
    info = {
        "directory_says": listed_count,
        "in_directory": len(directory),
        "only_linked_elsewhere": [u for u, src in found.items() if not src.startswith("/communities")],
    }
    return list(found), info


def parse_community(path: str) -> dict:
    soup = _get(path)
    name = soup.find("h1").get_text(strip=True)
    fields = {}
    for dt in soup.select("dl.detail dt"):
        fields[dt.get_text(strip=True)] = dt.find_next_sibling("dd")

    addr_lines = list(fields["Address"].stripped_strings)
    street = addr_lines[0]
    m = re.match(r"^(.*),\s*([A-Z]{2})\s+(\d{5})", addr_lines[-1])
    if not m:
        raise ValueError(f"Could not read the address on {path}: {addr_lines}")
    city, state, zip_code = m.groups()

    offerings = [b.get_text(strip=True) for b in fields["Care Offerings"].select(".badge")]
    text_of = lambda key: fields[key].get_text(strip=True) if key in fields else ""
    return {
        "slug": path.rsplit("/", 1)[-1],
        "url": config.SITE_BASE + path,
        "name": name,
        "street": street,
        "city": city,
        "state": state,
        "zip": zip_code,
        "care_offerings": offerings,
        "administrator": text_of("Administrator"),
        "phone": text_of("Phone"),
    }


def scrape() -> tuple[list[dict], dict]:
    urls, info = find_community_urls()
    locations = [parse_community(u) for u in urls]
    locations.sort(key=lambda l: l["name"])
    return locations, info


if __name__ == "__main__":
    locs, info = scrape()
    for l in locs:
        print(f'{l["name"]} | {l["street"]}, {l["city"]}, {l["state"]} {l["zip"]} | {", ".join(l["care_offerings"])}')
    print(len(locs), "locations.", info)
