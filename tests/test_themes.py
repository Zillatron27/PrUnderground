"""
UI theme presets (app/themes.py): completeness, the rendered CSS, and the
endpoint that stores a user's choice.
"""

import re
from dataclasses import fields

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.models import User
from app.themes import DEFAULT_THEME_ID, PRESETS, THEME_CSS, ThemeTokens

from .conftest import log_in_as, make_user, post_form

# The ids and names APXM uses (apxm/lib/theme/presets.ts), in its order.
APXM_PRESETS = [
    ("prun", "PrUn"),
    ("drydock", "DryDock"),
    ("crt", "CRT"),
    ("vivid", "Vivid"),
    ("colorblind", "Colorblind"),
]

HEX_COLOUR = re.compile(r"^#[0-9a-f]{6}$")


def test_preset_ids_and_names_match_apxm() -> None:
    assert [(preset.id, preset.name) for preset in PRESETS] == APXM_PRESETS


def test_preset_ids_are_unique() -> None:
    ids = [preset.id for preset in PRESETS]
    assert len(ids) == len(set(ids))


def test_default_is_prun() -> None:
    assert DEFAULT_THEME_ID == "prun"


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
def test_every_preset_defines_every_token_as_a_hex_colour(preset) -> None:
    for field in fields(ThemeTokens):
        value = getattr(preset.tokens, field.name)
        assert HEX_COLOUR.match(value), f"{preset.id}.{field.name} = {value!r}"


def test_rendered_css_has_one_block_per_preset_with_prun_as_root_default() -> None:
    assert THEME_CSS.startswith(':root,\n[data-ui-theme="prun"] {')
    for preset in PRESETS:
        assert THEME_CSS.count(f'[data-ui-theme="{preset.id}"]') == 1
    assert THEME_CSS.count(":root") == 1


def test_rendered_css_declares_every_token_in_every_block() -> None:
    blocks = re.findall(r"\{([^}]*)\}", THEME_CSS)
    assert len(blocks) == len(PRESETS)
    for block in blocks:
        declared = re.findall(r"(--[a-z0-9-]+):", block)
        assert declared == ["--" + field.name.replace("_", "-") for field in fields(ThemeTokens)]


def test_pages_embed_the_theme_css_before_the_stylesheet(client: TestClient) -> None:
    html = client.get("/auth/login").text
    assert THEME_CSS in html
    assert html.index(THEME_CSS) < html.index("/static/css/style.css")


def test_logged_in_users_theme_is_applied_before_first_paint(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    user.ui_theme = "crt"
    db.commit()
    log_in_as(client, user)

    html = client.get("/auth/account").text

    assert 'var uiTheme = "crt"' in html


def test_stored_palette_and_tile_style_are_written_as_js_string_literals(
    client: TestClient, db: Session
) -> None:
    # update_theme only stores allow-listed values; this guards the template
    # itself, so a value that got into the database some other way still
    # cannot end the string or the script.
    user = make_user(db, "alice")
    user.color_palette = "x'</script>"
    user.tile_style = "lite"
    db.commit()
    log_in_as(client, user)

    html = client.get("/auth/account").text

    assert "var theme = \"x\\u0027\\u003c/script\\u003e\"" in html
    assert 'var tileStyle = "lite"' in html


@pytest.mark.parametrize("theme_id", [preset.id for preset in PRESETS])
def test_update_theme_accepts_and_stores_each_preset(
    client: TestClient, db: Session, theme_id: str
) -> None:
    user = make_user(db, "alice")
    log_in_as(client, user)

    response = post_form(client, "/auth/update-theme", {"ui_theme": theme_id})

    assert response.status_code == 200
    assert response.json() == {"ok": True}
    db.expire_all()
    assert db.get(User, user.id).ui_theme == theme_id


def test_update_theme_rejects_an_unknown_theme_and_keeps_the_stored_one(
    client: TestClient, db: Session
) -> None:
    user = make_user(db, "alice")
    user.ui_theme = "vivid"
    db.commit()
    log_in_as(client, user)

    response = post_form(client, "/auth/update-theme", {"ui_theme": "neon"})

    assert response.status_code == 400
    db.expire_all()
    assert db.get(User, user.id).ui_theme == "vivid"


def test_update_theme_requires_login(client: TestClient) -> None:
    response = post_form(client, "/auth/update-theme", {"ui_theme": "crt"})

    assert response.status_code == 401


def test_account_page_has_one_labelled_radio_per_preset(client: TestClient, db: Session) -> None:
    log_in_as(client, make_user(db, "alice"))

    html = client.get("/auth/account").text

    values = re.findall(r'<input type="radio" name="ui-theme" value="([^"]+)">', html)
    assert values == [preset.id for preset in PRESETS]
    for preset in PRESETS:
        assert f'<span class="palette-name">{preset.name}</span>' in html


# --- Contrast -----------------------------------------------------------------
#
# WCAG 2.x AA for normal text (4.5:1) in every preset. Almost all of the
# site's text is 11-14px, so no large-text exemption applies. Computed here
# rather than with app.themes.contrast_ratio so the test does not trust the
# code it checks.
#
# Form fields are bounded by --border-input, asserted at 3:1 (non-text
# contrast) below.

AA_TEXT = 4.5


def _luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(first: str, second: str) -> float:
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


STATUS_AND_FEEDBACK = [
    "status_ok",
    "status_low",
    "status_out",
    "status_mto",
    "status_unlimited",
    "color_success",
    "color_warning",
    "color_error",
    "color_info",
]

# (text token, background token): every pair the site paints text with.
TEXT_PAIRS = (
    [(text, bg) for text in ("text_primary", "text_secondary") for bg in ("bg_primary", "bg_secondary", "bg_tertiary")]
    + [("text_tertiary", bg) for bg in ("bg_primary", "bg_secondary")]
    + [(colour, bg) for colour in STATUS_AND_FEEDBACK for bg in ("bg_primary", "bg_secondary")]
    + [("accent_primary", bg) for bg in ("bg_primary", "bg_secondary")]
    + [("text_inverse", "accent_primary")]
    # Destructive buttons: light text on the danger fill, resting and hovered
    + [("text_primary", "danger_fill"), ("text_primary", "danger_fill_hover")]
)


def test_contrast_reference_values() -> None:
    assert _contrast("#ffffff", "#000000") == pytest.approx(21.0)
    assert _contrast("#777777", "#ffffff") == pytest.approx(4.48, abs=0.01)


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
@pytest.mark.parametrize("text, background", TEXT_PAIRS, ids=lambda pair: str(pair))
def test_text_reads_at_wcag_aa(preset, text: str, background: str) -> None:
    fg, bg = getattr(preset.tokens, text), getattr(preset.tokens, background)
    ratio = _contrast(fg, bg)
    assert ratio >= AA_TEXT, f"{preset.id}: {text} {fg} on {background} {bg} is {ratio:.2f}:1"


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
def test_danger_hover_is_darker_than_the_fill_and_keeps_the_error_hue(preset) -> None:
    tokens = preset.tokens
    assert _luminance(tokens.danger_fill_hover) < _luminance(tokens.danger_fill) < _luminance(tokens.color_error)
    # Same hue family: the strongest channel of the error colour stays the strongest.
    error = [int(tokens.color_error[i : i + 2], 16) for i in (1, 3, 5)]
    fill = [int(tokens.danger_fill[i : i + 2], 16) for i in (1, 3, 5)]
    assert error.index(max(error)) == fill.index(max(fill))


# Each badge: (text token, the colour its tint and border are drawn in).
BADGES = [
    ("badge_text_ok", "status_ok"),
    ("badge_text_low", "status_low"),
    ("badge_text_out", "status_out"),
    ("badge_text_mto", "status_mto"),
    ("badge_text_unlimited", "status_unlimited"),
    ("badge_text_info", "color_info"),
    ("badge_text_special", "listing_special"),
]


def _over(background: str, colour: str, alpha: float) -> str:
    """`colour` at `alpha` composited over `background`, as color-mix(... transparent) paints it."""
    channels = [
        round(alpha * int(colour[i : i + 2], 16) + (1 - alpha) * int(background[i : i + 2], 16))
        for i in (1, 3, 5)
    ]
    return "#" + "".join(f"{c:02x}" for c in channels)


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
@pytest.mark.parametrize("text, colour", BADGES, ids=lambda pair: str(pair))
def test_badge_text_reads_on_its_tint_over_every_row(preset, text: str, colour: str) -> None:
    tokens = preset.tokens
    for row in ("bg_secondary", "bg_tertiary", "bg_highlight"):
        tint = _over(getattr(tokens, row), getattr(tokens, colour), 0.15)
        ratio = _contrast(getattr(tokens, text), tint)
        assert ratio >= AA_TEXT, f"{preset.id}: {text} on {colour} tint over {row} is {ratio:.2f}:1"


# Narrow-view quantity digits are coloured with the badge text tokens and sit
# on plain, striped and hovered table rows.
QUANTITY_TEXT = ["badge_text_ok", "badge_text_low", "badge_text_out", "badge_text_mto", "badge_text_unlimited"]


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
@pytest.mark.parametrize("text", QUANTITY_TEXT)
def test_narrow_quantity_text_reads_on_every_row(preset, text: str) -> None:
    tokens = preset.tokens
    for row in ("bg_secondary", "bg_tertiary", "bg_highlight"):
        ratio = _contrast(getattr(tokens, text), getattr(tokens, row))
        assert ratio >= AA_TEXT, f"{preset.id}: {text} on {row} is {ratio:.2f}:1"


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
def test_form_field_border_is_visible_against_its_fill_and_surfaces(preset) -> None:
    tokens = preset.tokens
    for surface in ("bg_primary", "bg_secondary", "bg_tertiary"):
        ratio = _contrast(tokens.border_input, getattr(tokens, surface))
        assert ratio >= 3.0, f"{preset.id}: border_input on {surface} is {ratio:.2f}:1"


@pytest.mark.parametrize("preset", PRESETS, ids=lambda preset: preset.id)
def test_focus_ring_is_visible_on_every_surface(preset) -> None:
    # The :focus-visible outline is --accent-primary (style.css); 3:1 is the
    # non-text contrast a focus indicator needs.
    tokens = preset.tokens
    for surface in ("bg_primary", "bg_secondary", "bg_tertiary", "bg_highlight"):
        ratio = _contrast(tokens.accent_primary, getattr(tokens, surface))
        assert ratio >= 3.0, f"{preset.id}: accent_primary on {surface} is {ratio:.2f}:1"
