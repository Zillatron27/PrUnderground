"""
Free text in the listings and bundles tables (seller, bundle name, location)
is marked to give way with an ellipsis in narrow layouts, and keeps its full
value reachable: a title on the text or its cell, and a copy button with the
whole value. Exchange codes are never marked, so they are never cut. The
layout itself is checked in a browser; this checks the markup it relies on.
"""

import html as html_lib
import re
from datetime import datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import User

from .conftest import add_bundle, add_listing, log_in_as, make_user, table_body

LONG_NAME = "Maximilian Featherstonehaugh Worthington the Third of the Outer Rim Trading Consortium and Logistics"
LONG_LOCATION = "Free text pickup: ask in Discord near the gateway."
LONG_BUNDLE = "Complete starter base kit with habitation, farms, food processors, extra consumables and spare ships"

SQUEEZE_TEXT = re.compile(r'<(\w+) [^>]*class="[^"]*\bcell-squeeze-text\b[^"]*"[^>]*>')


def _long_seller(db: Session) -> User:
    user = make_user(db, "longseller")
    user.managing_director = LONG_NAME
    user.company_code = "ABCDEFGHIJ"
    db.commit()
    add_listing(db, user, quantity=5, location=LONG_LOCATION)
    add_listing(db, user, material_ticker="FE", quantity=5, location="Moria Station")
    add_bundle(db, user, name=LONG_BUNDLE, location=LONG_LOCATION,
               expires_at=datetime.now() + timedelta(days=5))
    return user


def _squeezed_values(body: str) -> list[str]:
    """The full value each ellipsis-able text offers: its own title, or its cell's."""
    values = []
    for match in SQUEEZE_TEXT.finditer(body):
        tag = match.group(0)
        title = re.search(r'title="([^"]*)"', tag)
        if title is None:
            cell = body[: match.start()].rsplit("<td", 1)[1]
            title = re.search(r'title="([^"]*)"', cell.split(">", 1)[0])
        assert title is not None, f"ellipsis-able text without a title: {tag}"
        values.append(html_lib.unescape(title.group(1)))
    return values


def test_browse_tables_give_every_free_text_its_full_value(client: TestClient, db: Session) -> None:
    _long_seller(db)

    listings = table_body(client.get("/listings/").text)
    bundles = table_body(client.get("/bundles/").text)

    assert f"[ABCDEFGHIJ] {LONG_NAME}" in _squeezed_values(listings)
    assert LONG_LOCATION in _squeezed_values(listings)
    assert LONG_BUNDLE in _squeezed_values(bundles)
    assert LONG_LOCATION in _squeezed_values(bundles)
    # The copy buttons still copy the whole value, not what is shown.
    assert f'data-copy="{LONG_NAME}"' in listings
    assert f'data-copy="{LONG_LOCATION}"' in listings


def test_owner_tables_give_every_free_text_its_full_value(client: TestClient, db: Session) -> None:
    user = _long_seller(db)
    log_in_as(client, user)

    for page in ("/dashboard", f"/u/{user.fio_username}"):
        html = client.get(page).text
        values = _squeezed_values(html.split("<tbody", 1)[1])
        assert LONG_LOCATION in values, page
        assert LONG_BUNDLE in values, page


def test_seller_code_gives_way_before_the_name(client: TestClient, db: Session) -> None:
    _long_seller(db)
    add_listing(db, make_user(db, "zillatron"), material_ticker="AL", quantity=5, location="ANT")

    body = table_body(client.get("/listings/").text)

    # The code and the name are separate elements, so the code can shrink
    # away first and the name keeps the ellipsis.
    assert '<span class="hide-medium seller-code">[ABCDEFGHIJ]&nbsp;</span>' in body
    assert f'<span class="seller-name">{LONG_NAME}</span>' in body
    # The name's floor is its first 10 characters, or all of a shorter name.
    assert "--seller-floor: 10ch" in body
    assert "--seller-floor: 9ch" in body
    # The code's floor stops at a four-letter code, "[XXXX] ".
    assert "--seller-code-floor: 7ch" in body
    assert "--seller-code-floor: 0ch" in body


def test_bundle_names_may_wrap_and_only_a_long_word_breaks_anywhere(client: TestClient, db: Session) -> None:
    user = _long_seller(db)
    add_bundle(db, user, name="Unbreakable" + "x" * 30)

    body = table_body(client.get("/bundles/").text)

    # Every bundle name can wrap in the wide layout; ordinary words keep
    # breaking only at spaces, a word over 20 characters anywhere.
    assert f'<span class="cell-squeeze wrap-when-wide"><strong class="cell-squeeze-text">{LONG_BUNDLE}</strong>' in body
    assert '<strong class="cell-squeeze-text cell-long-word">Unbreakable' in body


def test_a_wrapped_bundle_name_stops_at_two_lines_and_keeps_its_full_title(client: TestClient, db: Session) -> None:
    _long_seller(db)

    body = table_body(client.get("/bundles/").text)
    css = open("app/static/css/style.css").read()

    # The cell's title has the whole name however few lines show of it.
    assert f'<td class="col-name" title="{LONG_BUNDLE}">' in body
    # Where names wrap they are clamped to two lines.
    wide = css.split("@media (min-width: 776px) {", 1)[1].split("\n}\n", 1)[0]
    clamp_rule = wide.split(".listings-table .wrap-when-wide > .cell-squeeze-text {", 1)[1].split("}", 1)[0]
    assert "-webkit-line-clamp: 2;" in clamp_rule
    assert "display: -webkit-box;" in clamp_rule


def test_a_location_that_can_be_cut_carries_its_hidden_floor(client: TestClient, db: Session) -> None:
    user = _long_seller(db)
    add_listing(db, user, material_ticker="AL", quantity=5, location="ANT")

    body = table_body(client.get("/listings/").text)

    # The invisible copy that keeps a station's full name whole in the wide
    # bundles tables is hidden from screen readers; a typed exchange code,
    # never cut, has none.
    assert '<span class="location-floor" aria-hidden="true">Moria Station</span>' in body
    assert '<span class="location-floor" aria-hidden="true">ANT</span>' not in body


def test_exchange_codes_are_never_cut(client: TestClient, db: Session) -> None:
    user = _long_seller(db)
    add_listing(db, user, material_ticker="AL", quantity=5, location="ANT")

    body = table_body(client.get("/listings/").text)

    station = re.search(r'<span class="([^"]*)" title="Moria Station">MOR</span>', body)
    typed = re.findall(r'<span class="([^"]*)" title="ANT">ANT</span>', body)
    assert station is not None and len(typed) == 2
    for classes in [station.group(1), *typed]:
        assert "cell-squeeze-text" not in classes
