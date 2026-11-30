"""
Recover Open Philanthropy grants that the Coefficient Giving database dropped.

When Open Philanthropy became Coefficient Giving, some grant pages were not
carried over to the new site (for example the March 2017 Rutgers nuclear
winter grant, whose 2020 follow-on is still listed). This module lists every
grant page the old site ever published, using archived copies of its grant
sitemaps plus the Wayback CDX index. It then downloads the archived page of
every grant whose address is not in the current database, parses the grant
facts, and checks whether the same grant is in the current data under a new
address.

Raw pages are cached in data/raw/wayback/openphilanthropy_grants/ (gitignored).
The result is data/processed/op_archived_grants.csv.

Run with:
    uv run python3 -m src.op_archive
"""

import html
import re
import time
import urllib.parse
from pathlib import Path

import pandas as pd

from src.wayback import CDX_URL, SNAPSHOT_URL, VIEW_URL, http_get

OLD_SITE = "https://www.openphilanthropy.org/"
CACHE_DIR = Path("data/raw/wayback/openphilanthropy_grants")
CURRENT_CSV = Path("data/processed/coefficient_giving_grants.csv")
OUTPUT_CSV = Path("data/processed/op_archived_grants.csv")
SITEMAP_SNAPSHOTS = [
    ("20230810044205", "grants-sitemap.xml"),
    ("20230801173456", "grants-sitemap2.xml"),
    ("20240501193802", "grants-sitemap.xml"),
    ("20240501201805", "grants-sitemap2.xml"),
    ("20240501201806", "grants-sitemap3.xml"),
    ("20251101051159", "grants-sitemap.xml"),
    ("20251101043932", "grants-sitemap2.xml"),
    ("20251101051416", "grants-sitemap3.xml"),
]
PAGE_TIMESTAMP = "20251001000000"
SLUG_PATTERN = r"[a-z0-9][a-z0-9\-]*"
MONTHS = {
    m: i + 1
    for i, m in enumerate(
        [
            "january",
            "february",
            "march",
            "april",
            "may",
            "june",
            "july",
            "august",
            "september",
            "october",
            "november",
            "december",
        ]
    )
}
AMOUNT_TOLERANCE = 0.001


def cached_get(name, url, retries=5):
    """
    Downloads a URL once and keeps the body in the cache folder.

    Arguments:
        name (str): cache file name
        url (str): the URL to download
        retries (int): download attempts before giving up

    Returns:
        str: the response body.
    """
    path = CACHE_DIR / name
    if path.exists():
        return path.read_text()
    body = http_get(url, retries=retries)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body)
    time.sleep(4)
    return body


def slugs_from_sitemap(xml):
    """
    Extracts grant slugs from a grants sitemap.

    Arguments:
        xml (str): sitemap XML

    Returns:
        set: grant slugs.
    """
    pattern = rf"openphilanthropy\.org/grants/({SLUG_PATTERN})/?</loc>"
    return set(re.findall(pattern, xml))


def slugs_from_cdx(text):
    """
    Extracts grant slugs from CDX "urlkey" lines.

    Arguments:
        text (str): CDX output, one urlkey per line

    Returns:
        set: grant slugs.
    """
    pattern = rf"org,openphilanthropy\)/grants/({SLUG_PATTERN})"
    matches = (re.fullmatch(pattern, key) for key in text.split())
    return {match.group(1) for match in matches if match}


def archived_slugs():
    """
    Lists every grant slug in the archived sitemaps and the CDX index.

    Returns:
        set: grant slugs of the old site.
    """
    slugs = set()
    for timestamp, name in SITEMAP_SNAPSHOTS:
        url = SNAPSHOT_URL.format(timestamp=timestamp, url=OLD_SITE + name)
        slugs |= slugs_from_sitemap(cached_get(f"sitemap_{timestamp}_{name}", url))
    query = urllib.parse.urlencode(
        {
            "url": "openphilanthropy.org/grants/",
            "matchType": "prefix",
            "filter": "statuscode:200",
            "collapse": "urlkey",
            "fl": "urlkey",
        }
    )
    return slugs | slugs_from_cdx(cached_get("cdx_grants.txt", f"{CDX_URL}?{query}"))


def slug_of(url):
    """
    Gets the grant slug from a grant page URL.

    Arguments:
        url (str): the URL, e.g. https://x.org/grants/some-grant/

    Returns:
        str or None: the slug, None if the URL is not a grant page.
    """
    match = re.search(rf"/grants/({SLUG_PATTERN})/?$", str(url))
    return match.group(1) if match else None


def page_field(page, label):
    """
    Reads one "Label: value" fact from a grant page.

    Arguments:
        page (str): page HTML
        label (str): the label, e.g. "Amount"

    Returns:
        str or None: the value, None if absent.
    """
    match = re.search(rf">\s*{label}:\s*([^<]+?)\s*<", page)
    return html.unescape(match.group(1)).strip() if match else None


def page_categories(page):
    """
    Reads the category links from a grant page header. Older pages label
    them "Category:", newer ones "Focus Area:" or "Portfolio Area:".

    Arguments:
        page (str): page HTML

    Returns:
        str: the categories joined with " | ".
    """
    pattern = r">\s*(?:Category|Focus Area|Portfolio Area):\s*([^<]+?)\s*<"
    found = re.findall(pattern, page)
    return " | ".join(dict.fromkeys(html.unescape(c).strip() for c in found))


def parse_amount(text):
    """
    Converts an amount text to US dollars.

    Foreign-currency grants state a dollar equivalent as "(approximately $X)".

    Arguments:
        text (str or None): e.g. "$2,982,206" or "€26,000 (approximately $25,458 ...)"

    Returns:
        float or None: the amount in US dollars, None if no dollar figure.
    """
    match = re.search(r"\$\s*([\d,]+(?:\.\d+)?)", text or "")
    return float(match.group(1).replace(",", "")) if match else None


def parse_award_date(text):
    """
    Converts an award date such as "March 2017" to "2017-03".

    Arguments:
        text (str or None): the award date text

    Returns:
        str or None: "YYYY-MM", None if it cannot be read.
    """
    match = re.fullmatch(r"([A-Za-z]+)\s+(\d{4})", (text or "").strip())
    if not match or match.group(1).lower() not in MONTHS:
        return None
    return f"{match.group(2)}-{MONTHS[match.group(1).lower()]:02d}"


def page_description(page):
    """
    Reads the first paragraph of the grant description.

    Only text before "Related Items" counts, since that section holds
    teasers of other grants.

    Arguments:
        page (str): page HTML

    Returns:
        str: the paragraph as plain text, empty if absent.
    """
    own_part = page.split("Related Items")[0]
    for paragraph in re.findall(r"<p[^>]*>(.*?)</p>", own_part, flags=re.S):
        text = html.unescape(re.sub(r"<[^>]+>", "", paragraph)).strip()
        if re.search(
            r"recommended (?:a|an|a total of)?\s*\S*\s*(?:grant|contract|funding)", text
        ):
            return re.sub(r"\s+", " ", text)
    return ""


def parse_grant_page(page):
    """
    Parses the facts of one archived grant page.

    Arguments:
        page (str): page HTML

    Returns:
        dict: title, recipient, amount, award month, categories, description.
    """
    title = re.search(r"<h1[^>]*>(.*?)</h1>", page, flags=re.S)
    award_month = parse_award_date(page_field(page, "Award Date"))
    return {
        "title": html.unescape(title.group(1)).strip() if title else None,
        "recipient": page_field(page, "Organization Name"),
        "amount_usd": parse_amount(page_field(page, "Amount")),
        "award_month": award_month,
        "award_year": int(award_month[:4]) if award_month else None,
        "old_category": page_categories(page),
        "description": page_description(page),
    }


def fetch_grant_page(slug):
    """
    Downloads (or reads from cache) the archived page of one grant.

    Some sitemap entries were never archived. Their failure is cached as an
    empty page so later runs do not ask the archive again.

    Arguments:
        slug (str): the grant slug

    Returns:
        str: the page HTML, empty if the page was never archived.
    """
    url = SNAPSHOT_URL.format(timestamp=PAGE_TIMESTAMP, url=f"{OLD_SITE}grants/{slug}/")
    try:
        return cached_get(f"{slug}.html", url, retries=2)
    except RuntimeError:
        (CACHE_DIR / f"{slug}.html").write_text("")
        return ""


def normalize_name(name):
    """
    Normalizes an organization name for matching.

    Arguments:
        name (str): the name

    Returns:
        str: lowercase letters and digits only.
    """
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def project_key(title):
    """
    Reduces a grant title to its project part for matching.

    Old titles read "Recipient — Project (2021)"; current titles hold only
    the project. The recipient prefix and parentheses are dropped.

    Arguments:
        title (str): the grant title

    Returns:
        str: the normalized project part.
    """
    project = re.split(r"\s[—–]\s", str(title))[-1]
    return normalize_name(re.sub(r"\([^)]*\)", "", project))


def same_recipient(current_recipients, name):
    """
    Checks which current recipients include a given organization.

    Current recipients can list several names joined with " | ".

    Arguments:
        current_recipients (pandas.Series): current recipient strings
        name (str or None): the archived recipient

    Returns:
        pandas.Series: True where one of the listed names is the same.
    """
    key = normalize_name(name)
    return current_recipients.fillna("").map(
        lambda names: key in {normalize_name(part) for part in names.split(" | ")}
    )


def same_project(current_titles, title):
    """
    Checks which current titles describe the same project.

    Arguments:
        current_titles (pandas.Series): current grant titles
        title (str): the archived grant title

    Returns:
        pandas.Series: True where one project text contains the other.
    """
    key = project_key(title)
    current_keys = current_titles.map(project_key)
    return current_keys.map(
        lambda other: bool(key and other) and (key in other or other in key)
    )


def find_current_match(grant, current):
    """
    Finds the grant in the current database: same amount and year (within
    one), plus the same recipient or the same project title. The title rule
    catches grants listed under a renamed recipient or an individual.

    Arguments:
        grant (dict): parsed archived grant
        current (pandas.DataFrame): current Coefficient Giving grants

    Returns:
        str or None: the matching current source URL, None if not found.
    """
    if grant["amount_usd"] is None or grant["award_year"] is None:
        return None
    close_amount = (current["amount_usd"] - grant["amount_usd"]).abs() <= (
        AMOUNT_TOLERANCE * grant["amount_usd"]
    )
    close_year = (current["award_year"] - grant["award_year"]).abs() <= 1
    candidates = current[close_amount & close_year]
    by_name = same_recipient(candidates["recipient"], grant["recipient"])
    by_project = same_project(candidates["title"], grant["title"])
    same = by_name.astype(bool) | by_project.astype(bool)
    hits = candidates[same]
    return hits["source_url"].iloc[0] if len(hits) else None


def archived_grant_row(slug, page, current):
    """
    Builds one output row for an archived grant page.

    Arguments:
        slug (str): the grant slug
        page (str): page HTML
        current (pandas.DataFrame): current Coefficient Giving grants

    Returns:
        dict: parsed facts plus the archive link and the current match.
    """
    grant = parse_grant_page(page)
    match = find_current_match(grant, current)
    old_url = f"{OLD_SITE}grants/{slug}/"
    return {
        "slug": slug,
        "archived": bool(page),
        **grant,
        "archive_url": VIEW_URL.format(timestamp=PAGE_TIMESTAMP[:8], url=old_url),
        "current_match_url": match,
        "missing_from_current": match is None and grant["amount_usd"] is not None,
    }


def main():
    """
    Lists old grant pages, fetches the ones not in the current data and
    writes the comparison table.

    Returns:
        None
    """
    current = pd.read_csv(CURRENT_CSV)
    candidates = sorted(archived_slugs() - set(current["source_url"].map(slug_of)))
    print(f"{len(candidates)} old grant pages not at a current address")
    rows = []
    for number, slug in enumerate(candidates, start=1):
        if number % 50 == 0:
            print(f"  {number}/{len(candidates)}")
        rows.append(archived_grant_row(slug, fetch_grant_page(slug), current))
    table = pd.DataFrame(rows).sort_values(["award_month", "slug"])
    table.to_csv(OUTPUT_CSV, index=False)
    missing = table[table["missing_from_current"]]
    print(f"Never archived: {(~table['archived']).sum()}")
    no_amount = table["archived"] & table["amount_usd"].isna()
    print(f"Archived but no dollar amount: {no_amount.sum()}")
    total = missing["amount_usd"].sum()
    print(f"Missing from current data: {len(missing)} grants, ${total:,.0f}")
    print(f"Saved {OUTPUT_CSV}")


if __name__ == "__main__":
    main()
