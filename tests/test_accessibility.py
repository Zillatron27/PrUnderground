"""
Accessibility markup checkable on the server: roles, names, labels and
states rendered into the pages. Keyboard behaviour lives in app.js and is
checked in a browser.
"""

import re

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from .conftest import log_in_as, make_user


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
