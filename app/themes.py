"""
UI colour themes: the single source of truth for every chrome colour.

Each preset is a complete set of colour tokens. The tokens are emitted as CSS
custom properties, once per preset, in an inline <style> in base.html's head
(see THEME_CSS), and the stylesheet reads colours only through them. The
active preset is chosen by the `data-ui-theme` attribute on <html>; `prun` is
also the :root default, so a missing or unknown value renders as PrUn.

`data-ui-theme` is unrelated to `data-theme`, which selects the material
category palette (rPrUn's colours) and is literal CSS on purpose.
"""

from dataclasses import dataclass, fields


@dataclass(frozen=True)
class ThemeTokens:
    """
    Every colour the stylesheet uses for chrome. A dataclass rather than a
    dict so that a preset missing a token fails at import, not in a browser.
    Each field becomes a CSS custom property: bg_primary -> --bg-primary.
    """

    # Surfaces, darkest to lightest
    bg_primary: str
    bg_secondary: str
    bg_tertiary: str
    bg_highlight: str
    # Borders
    border_subtle: str
    border_medium: str
    border_strong: str
    # Text
    text_primary: str
    text_secondary: str
    text_tertiary: str
    text_inverse: str  # text on accent-coloured fills
    # Accents
    accent_primary: str  # interactive: links, active tabs, focus rings
    accent_brand: str  # brand highlight: logo, headings, primary button, selection
    accent_brand_hover: str  # primary button hover
    # Stock status
    status_ok: str
    status_low: str
    status_out: str
    status_mto: str  # made to order
    status_unlimited: str
    # Feedback (alerts, form errors, destructive actions)
    color_success: str
    color_warning: str
    color_error: str
    color_error_hover: str  # danger button hover
    color_info: str
    # Badge for "special" listings (standing listings use color-info)
    listing_special: str
    # Neutral compact button (Edit) — its own grey ramp, between borders and text
    button_neutral_bg: str
    button_neutral_bg_hover: str
    button_neutral_text: str


@dataclass(frozen=True)
class ThemePreset:
    id: str
    name: str
    tokens: ThemeTokens


# PrUn — PrUnderground's own colours, the default.
PRUN = ThemeTokens(
    bg_primary="#0d0d15",
    bg_secondary="#1a1a28",
    bg_tertiary="#252535",
    bg_highlight="#2a2a3c",
    border_subtle="#2a2a3c",
    border_medium="#3a3a50",
    border_strong="#4a4a60",
    text_primary="#e0e0e8",
    text_secondary="#a0a0b0",
    text_tertiary="#606070",
    text_inverse="#0d0d15",
    accent_primary="#40c8c8",
    accent_brand="#f0b830",
    accent_brand_hover="#d4a028",
    status_ok="#40c040",
    status_low="#e67e22",
    status_out="#d9534f",
    status_mto="#a050c0",
    status_unlimited="#40c8c8",
    color_success="#40c040",
    color_warning="#e08030",
    color_error="#e04040",
    color_error_hover="#c03030",
    color_info="#40c8c8",
    listing_special="#5cb85c",
    button_neutral_bg="#404050",
    button_neutral_bg_hover="#505060",
    button_neutral_text="#c8c8d0",
)


DEFAULT_THEME_ID = "prun"

# Display order in the picker.
PRESETS: tuple[ThemePreset, ...] = (
    ThemePreset("prun", "PrUn", PRUN),
)

THEME_IDS: frozenset[str] = frozenset(preset.id for preset in PRESETS)


def css_variable_name(token: str) -> str:
    return "--" + token.replace("_", "-")


def render_theme_css() -> str:
    """One block of custom properties per preset; the default also claims :root."""
    blocks = []
    for preset in PRESETS:
        selector = f'[data-ui-theme="{preset.id}"]'
        if preset.id == DEFAULT_THEME_ID:
            selector = f":root,\n{selector}"
        declarations = "\n".join(
            f"    {css_variable_name(field.name)}: {getattr(preset.tokens, field.name)};"
            for field in fields(ThemeTokens)
        )
        blocks.append(f"{selector} {{\n{declarations}\n}}")
    return "\n".join(blocks)


# Computed once: the presets are constants.
THEME_CSS = render_theme_css()
