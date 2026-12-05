"""
Accessibility markup checkable on the server: roles, names, labels and
states rendered into the pages. Keyboard behaviour lives in app.js and is
checked in a browser.
"""

import re
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import add_bundle, add_listing, log_in_as, make_user, post_form


def test_appearance_option_groups_are_labelled_radio_groups(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "alice"))

    html = client.get("/auth/account").text

    for label_id, text in (
        ("ui-theme-label", "Theme"),
        ("palette-label", "Material Colors"),
        ("tile-style-label", "Tile Style"),
    ):
        assert f'id="{label_id}">{text}</div>' in html
        assert f'role="radiogroup" aria-labelledby="{label_id}"' in html
    # Every option is a real radio input: none is hidden from the keyboard by
    # markup (the stylesheet hides them visually only).
    assert len(re.findall(r'<input type="radio" name="palette" value="[^"]+">', html)) == 4
    assert len(re.findall(r'<input type="radio" name="tile-style" value="[^"]+">', html)) == 2


def test_every_page_starts_with_a_skip_link_to_main(client: TestClient) -> None:
    html = client.get("/listings/").text

    assert '<html lang="en"' in html
    body = html[html.index("<body>"):]
    first_link = re.search(r"<a [^>]*>", body).group(0)
    assert first_link == '<a href="#main" class="skip-link">'
    assert '<main class="container" id="main" tabindex="-1">' in html


def test_menu_toggle_is_a_named_button_controlling_the_nav_links(client: TestClient) -> None:
    html = client.get("/listings/").text

    assert (
        '<button type="button" class="nav-toggle" aria-expanded="false" '
        'aria-controls="nav-links" aria-label="Menu">'
    ) in html
    assert '<div class="nav-links" id="nav-links">' in html
    assert 'type="checkbox"' not in html


def test_sortable_headers_are_buttons_with_the_sort_state(client: TestClient, db: Session) -> None:
    add_listing(db, make_user(db, "alice"), quantity=5)

    html = client.get("/listings/?sort=price:desc,material:asc").text

    headers = re.findall(r'<th class="col-(\w+) sortable" data-column="\1"([^>]*)>\s*<button type="button" '
                         r'class="sort-button">([^<]*)', html)
    assert [(column, label.strip()) for column, _, label in headers] == [
        ("material", "Material"), ("status", "Status"), ("quantity", "Qty"),
        ("price", "Price"), ("location", "Location"), ("updated", "Updated"),
    ]
    # aria-sort only on the column sorted by first.
    attributes = {column: attrs for column, attrs, _ in headers}
    assert attributes["price"] == ' aria-sort="descending"'
    assert all(attrs == "" for column, attrs in attributes.items() if column != "price")
    # Every sorted column says its direction in words; the arrow is hidden.
    assert html.count('<span class="sort-indicator" aria-hidden="true">') == 2
    assert '<span class="visually-hidden">, sorted descending</span>' in html
    assert '<span class="visually-hidden">, sorted ascending</span>' in html


def test_filter_toggle_reports_and_controls_the_filter_drawer(client: TestClient) -> None:
    for path in ("/listings/", "/bundles/"):
        html = client.get(path).text

        assert (
            '<button type="button" class="btn-small" id="filter-toggle" aria-expanded="false" '
            'aria-controls="filter-fields">'
        ) in html
        assert '<div class="filter-fields" id="filter-fields">' in html


def test_bundle_detail_is_a_labelled_modal_dialog(client: TestClient, db: Session) -> None:
    bundle = add_bundle(db, make_user(db, "alice"), name="Hull kit")

    html = client.get(f"/bundles/{bundle.id}/detail").text

    assert '<div class="modal-content" role="dialog" aria-modal="true" aria-labelledby="bundle-modal-title">' in html
    assert '<h2 id="bundle-modal-title">Hull kit</h2>' in html
    assert '<button type="button" class="modal-close" aria-label="Close">' in html


def test_copy_buttons_are_named_and_copies_are_announced(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    user.discord_username = "alice#1"
    db.commit()
    add_listing(db, user, quantity=5, location="Moria Station")

    html = client.get("/u/alice").text

    buttons = re.findall(r'<button type="button" class="copy-btn"[^>]*>', html)
    assert buttons
    for button in buttons:
        title = re.search(r'title="([^"]+)"', button).group(1)
        assert f'aria-label="{title}"' in button
    assert html.count('aria-hidden="true" focusable="false"') == len(buttons)
    assert '<div id="live-status" class="visually-hidden" role="status"></div>' in html


def test_status_dots_have_their_status_in_words(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user, material_ticker="FE", quantity=0)
    add_listing(db, user, material_ticker="AL", quantity=5)
    add_listing(db, user, material_ticker="SI", quantity=500)

    html = client.get("/u/alice").text

    dots = re.findall(r'<span class="status-dot [^"]+"[^>]*>', html)
    assert sorted(dots) == sorted([
        '<span class="status-dot out" role="img" aria-label="Out of stock" title="Out of stock">',
        '<span class="status-dot low" role="img" aria-label="Low stock" title="Low stock">',
        '<span class="status-dot instock" role="img" aria-label="In stock" title="In stock">',
    ])


def test_bundle_item_fields_and_the_discord_text_are_labelled(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    bundle = add_bundle(db, user, items=[("RAT", 2), ("DW", 3)])
    log_in_as(client, user)

    form = client.get(f"/bundles/{bundle.id}/edit").text
    dashboard = client.get("/dashboard").text

    tickers = re.findall(r'<input type="text" name="item_ticker_[^"]+"[^>]*>', form)
    quantities = re.findall(r'<input type="number" name="item_qty_[^"]+"[^>]*>', form)
    # Two rendered rows plus the row template used by "+ Add Item".
    assert len(tickers) == len(quantities) == 3
    assert all('aria-label="Material"' in field for field in tickers)
    assert all('aria-label="Quantity"' in field for field in quantities)
    assert 'aria-labelledby="discord-export-title" aria-describedby="discord-export-hint"' in dashboard
    assert '<h2 id="discord-export-title">Share to Discord</h2>' in dashboard


def test_errors_are_alerts_and_confirmations_are_status_messages(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    log_in_as(client, user)

    account = client.get("/auth/account?updated=1&contact_updated=1&template_updated=1").text
    dashboard = client.get("/dashboard").text
    error = post_form(client, "/auth/update-discord-template", {"discord_template": "{nope}"}).text

    assert account.count('<div class="alert alert-success" role="status">') == 3
    assert '<div id="import-result" class="import-result" role="status"></div>' in account
    assert '<div class="fio-status-bar" id="fio-status" role="status"' in dashboard
    assert '<div class="alert alert-error" role="alert">' in error


def test_home_page_headings_do_not_skip_a_level(client: TestClient) -> None:
    html = client.get("/").text

    levels = [int(level) for level in re.findall(r"<h([1-6])[ >]", html)]
    assert levels[0] == 1 and levels.count(1) == 1
    assert all(later - earlier <= 1 for earlier, later in zip(levels, levels[1:]))


def test_narrow_quantities_carry_their_status_in_words(client: TestClient, db: Session) -> None:
    user = make_user(db, "alice")
    add_listing(db, user, material_ticker="FE", quantity=0)
    add_listing(db, user, material_ticker="AL", quantity=5)
    add_listing(db, user, material_ticker="SI", quantity=500)
    add_listing(db, user, material_ticker="CU")

    html = client.get("/u/alice").text

    narrow = re.findall(r'<span class="qty-value (qty-\w+) show-narrow">(.*?)</span>\s*</td>', html, re.S)
    assert sorted(narrow) == sorted([
        ("qty-out", '0<span class="visually-hidden">, out of stock</span>'),
        ("qty-low", '5<span class="visually-hidden">, low stock</span>'),
        ("qty-ok", '500<span class="visually-hidden">, in stock</span>'),
        ("qty-neutral", "—"),
    ])


def test_stale_stock_warning_is_in_the_text_not_only_a_tooltip(client: TestClient, db: Session) -> None:
    add_listing(db, make_user(db, "alice"), storage_id="base-1", available_quantity=42,
                stock_synced_at=datetime(2026, 1, 1, 12, 0, 0))

    html = client.get("/listings/").text

    assert '<span class="visually-hidden">, FIO stock not refreshed in over a day</span>' in html
