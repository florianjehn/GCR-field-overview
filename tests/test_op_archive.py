import pandas as pd

from src.op_archive import (
    archived_grant_row,
    find_current_match,
    parse_amount,
    parse_award_date,
    parse_grant_page,
    project_key,
    slug_of,
    slugs_from_cdx,
    slugs_from_sitemap,
)

PAGE = """<html><body>
<h1>Rutgers University &#8212; Nuclear Conflict Climate Modeling</h1>
<a href="/grants?focus-area=longtermism">
    Category: Longtermism   </a>
<a href="/grants?organization-name=rutgers">Organization Name: Rutgers University</a>
<p>Amount: $2,982,206</p>
<p>Award Date: March 2017</p>
<p>Photo caption</p>
<p>The Open Philanthropy Project recommended a grant of $2,982,206 over
three years to <a href="#">Professor Alan Robock</a> via Rutgers University.</p>
</body></html>"""

CURRENT = pd.DataFrame(
    {
        "recipient": [
            "Rutgers University",
            "Rutgers University",
            "Centre for Effective Altruism | Effective Ventures Foundation USA",
            None,
        ],
        "title": [
            "Nuclear Conflict Climate Modeling",
            "Ethical Protections",
            "General Support for the Centre for Effective Altruism",
            "Support for London Group Organizers",
        ],
        "amount_usd": [3000000.0, 150416.0, 4700000.0, 125000.0],
        "award_year": [2020, 2023, 2023, 2022],
        "source_url": [
            "https://c.org/grants/a/",
            "https://c.org/grants/b/",
            "https://c.org/grants/c/",
            "https://c.org/grants/d/",
        ],
    }
)


def test_slugs_from_sitemap():
    """
    Tests that grant slugs are read from sitemap entries only.
    """
    xml = (
        "<loc>https://www.openphilanthropy.org/grants/a-grant/</loc>"
        "<loc>https://www.openphilanthropy.org/grants/</loc>"
        "<loc>https://www.openphilanthropy.org/grants/b-2020</loc>"
    )
    assert slugs_from_sitemap(xml) == {"a-grant", "b-2020"}


def test_slugs_from_cdx_skips_query_and_listing_urls():
    """
    Tests that only plain grant page urlkeys yield slugs.
    """
    text = (
        "org,openphilanthropy)/grants 2022 https://x\n"
        "org,openphilanthropy)/grants/a-grant 2022 https://x\n"
        "org,openphilanthropy)/grants?focus-area=x 2022 https://x\n"
    )
    assert slugs_from_cdx(text) == {"a-grant"}


def test_slug_of():
    """
    Tests slug extraction from grant URLs, with and without trailing slash.
    """
    assert slug_of("https://c.org/grants/rutgers-2020/") == "rutgers-2020"
    assert slug_of("https://c.org/grants/rutgers") == "rutgers"
    assert slug_of("https://c.org/research/x/") is None
    assert slug_of(float("nan")) is None


def test_parse_amount_dollars_and_foreign_currency():
    """
    Tests dollar amounts and the dollar equivalent of foreign amounts.
    """
    assert parse_amount("$2,982,206") == 2982206.0
    assert parse_amount("€26,000 (approximately $25,458 at the time)") == 25458.0
    assert parse_amount("£10,000") is None
    assert parse_amount(None) is None


def test_parse_award_date():
    """
    Tests month-year parsing and rejection of unreadable dates.
    """
    assert parse_award_date("March 2017") == "2017-03"
    assert parse_award_date(" december 2020 ") == "2020-12"
    assert parse_award_date("Spring 2017") is None
    assert parse_award_date(None) is None


def test_parse_grant_page():
    """
    Tests that all grant facts are read from an archived page.
    """
    grant = parse_grant_page(PAGE)
    assert grant["title"] == "Rutgers University — Nuclear Conflict Climate Modeling"
    assert grant["recipient"] == "Rutgers University"
    assert grant["amount_usd"] == 2982206.0
    assert grant["award_month"] == "2017-03"
    assert grant["award_year"] == 2017
    assert grant["old_category"] == "Longtermism"
    assert grant["description"].startswith("The Open Philanthropy Project recommended")
    assert "Professor Alan Robock" in grant["description"]


def test_find_current_match_needs_name_amount_and_year():
    """
    Tests that a recipient match needs a close amount and a year within one.
    """
    grant = {
        "recipient": "Rutgers University",
        "title": "Rutgers University — Other Project",
        "amount_usd": 3000000.0,
        "award_year": 2021,
    }
    assert find_current_match(grant, CURRENT) == "https://c.org/grants/a/"
    assert find_current_match({**grant, "award_year": 2017}, CURRENT) is None
    assert find_current_match({**grant, "amount_usd": 2982206.0}, CURRENT) is None
    assert find_current_match({**grant, "recipient": "Princeton"}, CURRENT) is None
    assert find_current_match({**grant, "amount_usd": None}, CURRENT) is None


def test_archived_grant_row_flags_missing_grant():
    """
    Tests that the 2017 Rutgers grant is flagged as missing with an archive link.
    """
    row = archived_grant_row("rutgers-2017", PAGE, CURRENT)
    assert row["missing_from_current"]
    assert row["current_match_url"] is None
    assert "web.archive.org/web/" in row["archive_url"]
    assert row["archive_url"].endswith("openphilanthropy.org/grants/rutgers-2017/")


def test_archived_grant_row_for_never_archived_page():
    """
    Tests that a page the archive never captured is recorded, not counted missing.
    """
    row = archived_grant_row("never-archived", "", CURRENT)
    assert not row["archived"]
    assert row["amount_usd"] is None
    assert not row["missing_from_current"]


def test_fetch_grant_page_caches_failed_download(tmp_path, monkeypatch):
    """
    Tests that a failed download returns an empty page and is cached as such.
    """
    import src.op_archive as op_archive

    def fail(url, retries):
        raise RuntimeError(url)

    monkeypatch.setattr(op_archive, "CACHE_DIR", tmp_path)
    monkeypatch.setattr(op_archive, "http_get", fail)
    assert op_archive.fetch_grant_page("gone") == ""
    assert (tmp_path / "gone.html").read_text() == ""
    assert op_archive.fetch_grant_page("gone") == ""


def test_parse_grant_page_reads_portfolio_area():
    """
    Tests that newer pages' "Portfolio Area:" and "Focus Area:" labels count.
    """
    page = PAGE.replace("Category: Longtermism", "Portfolio Area: Housing Policy")
    assert parse_grant_page(page)["old_category"] == "Housing Policy"
    page = PAGE.replace("Category: Longtermism", "Focus Area: Farm Animal Welfare")
    assert parse_grant_page(page)["old_category"] == "Farm Animal Welfare"


def test_project_key_drops_recipient_prefix_and_parentheses():
    """
    Tests that old "Recipient — Project (year)" titles reduce to the project.
    """
    assert project_key("Tarbell — General Support (2024)") == "generalsupport"
    assert project_key("Support for London Group Organizers") == (
        "supportforlondongrouporganizers"
    )


def test_find_current_match_by_listed_recipient_or_project_title():
    """
    Tests matches through one of several listed recipients and, for grants
    to individuals, through the project title.
    """
    evf = {
        "recipient": "Centre for Effective Altruism",
        "title": "Centre for Effective Altruism — General Support (EVF USA, 2023)",
        "amount_usd": 4700000.0,
        "award_year": 2023,
    }
    assert find_current_match(evf, CURRENT) == "https://c.org/grants/c/"
    person = {
        "recipient": None,
        "title": "Sam Glendenning — Support for London Group Organizers",
        "amount_usd": 125000.0,
        "award_year": 2022,
    }
    assert find_current_match(person, CURRENT) == "https://c.org/grants/d/"
    other_project = {**person, "title": "Jo Doe — Book Distribution"}
    assert find_current_match(other_project, CURRENT) is None


def test_page_description_skips_related_items_and_reads_contracts():
    """
    Tests that contracts count and teasers of other grants are ignored.
    """
    from src.op_archive import page_description

    page = (
        "<p>Open Philanthropy recommended a contract of $30,000 to X.</p>"
        "<h2>Related Items</h2><p>Open Philanthropy recommended a grant to Y.</p>"
    )
    assert (
        page_description(page)
        == "Open Philanthropy recommended a contract of $30,000 to X."
    )
    teaser_only = "<h2>Related Items</h2><p>Open Philanthropy recommended a grant.</p>"
    assert page_description(teaser_only) == ""
