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

Rgb = tuple[int, int, int]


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
    color_info: str
    # Badge for "special" listings (standing listings use color-info)
    listing_special: str
    # Neutral compact button (Edit) — its own grey ramp, between borders and text
    button_neutral_bg: str
    button_neutral_bg_hover: str
    button_neutral_text: str
    # Set by rule from the colours above, in every preset (see rule_tokens)
    danger_fill: str  # destructive button (Delete, Remove, Log out)
    danger_fill_hover: str
    # Badge text: each badge colour lifted to read on its own tinted fill
    badge_text_ok: str
    badge_text_low: str
    badge_text_out: str  # also the Expired badge
    badge_text_mto: str
    badge_text_unlimited: str
    badge_text_info: str  # Standing badge
    badge_text_special: str
    border_input: str  # boundary of form fields, 3:1 against what is around them


@dataclass(frozen=True)
class ThemePreset:
    id: str
    name: str
    tokens: ThemeTokens


# PrUn — PrUnderground's own colours, the default. Tertiary text, out of
# stock, made to order and error keep their hue at the least lightness that
# reads at 4.5:1 on bg-primary and bg-secondary (WCAG AA). The rule tokens
# are added below, once the rule functions exist.
PRUN_COLOURS = dict(
    bg_primary="#0d0d15",
    bg_secondary="#1a1a28",
    bg_tertiary="#252535",
    bg_highlight="#2a2a3c",
    border_subtle="#2a2a3c",
    border_medium="#3a3a50",
    border_strong="#4a4a60",
    text_primary="#e0e0e8",
    text_secondary="#a0a0b0",
    text_tertiary="#828294",
    text_inverse="#0d0d15",
    accent_primary="#40c8c8",
    accent_brand="#f0b830",
    accent_brand_hover="#d4a028",
    status_ok="#40c040",
    status_low="#e67e22",
    status_out="#da5854",
    status_mto="#ac67c8",
    status_unlimited="#40c8c8",
    color_success="#40c040",
    color_warning="#e08030",
    color_error="#e35050",
    color_info="#40c8c8",
    listing_special="#5cb85c",
    button_neutral_bg="#404050",
    button_neutral_bg_hover="#505060",
    button_neutral_text="#c8c8d0",
)


# ---------------------------------------------------------------------------
# Deriving the extra levels for the other presets
#
# The other presets take their core colours verbatim from APXM
# (apxm/lib/theme/presets.ts), which defines fewer levels than PrUnderground
# needs. Rule: each extra level is placed between the same two core tokens it
# sits between in PrUn, at the same fraction of the way across. The fraction
# is PrUn's value projected onto the straight line between its two anchors in
# sRGB (least squares over R, G and B, clamped to 0..1); the preset's value is
# the point at that fraction between the preset's own anchors, rounded per
# channel. So if PrUn's bg-tertiary is a third of the way from bg-secondary to
# border-medium, every preset's bg-tertiary is too.
#
# One exception, for readability: a derived text level that would read below
# WCAG AA (4.5:1) on the backgrounds it is used on moves further towards its
# lighter anchor, in steps of 1%, until it reads. APXM's muted text sits just
# above 4.5:1, so tertiary text ends up close to it in those presets.
#
# token: (anchor at fraction 0, anchor at fraction 1)
DERIVED_FROM: dict[str, tuple[str, str]] = {
    "bg_tertiary": ("bg_secondary", "border_medium"),
    "bg_highlight": ("bg_secondary", "border_medium"),
    "border_subtle": ("bg_secondary", "border_medium"),
    "border_strong": ("border_medium", "text_secondary"),
    "text_tertiary": ("border_medium", "text_secondary"),
    "text_inverse": ("bg_primary", "bg_secondary"),
    "accent_brand_hover": ("accent_brand", "bg_primary"),
    "button_neutral_bg": ("border_medium", "text_secondary"),
    "button_neutral_bg_hover": ("border_medium", "text_secondary"),
    "button_neutral_text": ("text_secondary", "text_primary"),
}

# Derived text levels and the backgrounds they must read on.
MUST_READ_ON: dict[str, tuple[str, ...]] = {
    "text_tertiary": ("bg_primary", "bg_secondary"),
}

WCAG_AA_TEXT = 4.5
WCAG_NON_TEXT = 3.0


def hex_to_rgb(value: str) -> Rgb:
    return (int(value[1:3], 16), int(value[3:5], 16), int(value[5:7], 16))


def rgb_to_hex(rgb: Rgb) -> str:
    return "#{:02x}{:02x}{:02x}".format(*rgb)


def relative_luminance(value: str) -> float:
    """WCAG 2.x relative luminance of an sRGB colour."""

    def linear(channel: int) -> float:
        c = channel / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = hex_to_rgb(value)
    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)


def contrast_ratio(first: str, second: str) -> float:
    lighter, darker = sorted((relative_luminance(first), relative_luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def interpolation_fraction(value: str, start: str, end: str) -> float:
    """Where `value` sits on the sRGB line from `start` (0) to `end` (1)."""
    v, a, b = hex_to_rgb(value), hex_to_rgb(start), hex_to_rgb(end)
    direction = [eb - ea for ea, eb in zip(a, b)]
    length_squared = sum(d * d for d in direction)
    if length_squared == 0:
        return 0.0
    fraction = sum((ev - ea) * d for ev, ea, d in zip(v, a, direction)) / length_squared
    return min(1.0, max(0.0, fraction))


def interpolate(start: str, end: str, fraction: float) -> str:
    (r1, g1, b1), (r2, g2, b2) = hex_to_rgb(start), hex_to_rgb(end)
    return rgb_to_hex(
        (round(r1 + fraction * (r2 - r1)), round(g1 + fraction * (g2 - g1)), round(b1 + fraction * (b2 - b1)))
    )


def adjust_until_contrast(colour: str, towards: str, against: list[str], minimum: float) -> str:
    """
    `colour` moved towards `towards` in steps of 1% (in sRGB) until it has at
    least `minimum` contrast with every colour in `against`; unchanged if it
    already has. Moving towards black or a near-black darkens it, towards
    white lightens it; either way the hue stays close to the original.
    """
    fraction = 0.0
    value = colour
    while fraction < 1 and any(contrast_ratio(value, other) < minimum for other in against):
        fraction = min(1.0, fraction + 0.01)
        value = interpolate(colour, towards, fraction)
    return value


# How much darker the danger button gets on hover: a fixed step towards
# bg-primary from its fill, so the hover is always darker and reads too.
DANGER_HOVER_STEP = 0.15


# Badge text token: the colour its badge is drawn in.
BADGE_TEXT_FROM: dict[str, str] = {
    "badge_text_ok": "status_ok",
    "badge_text_low": "status_low",
    "badge_text_out": "status_out",
    "badge_text_mto": "status_mto",
    "badge_text_unlimited": "status_unlimited",
    "badge_text_info": "color_info",
    "badge_text_special": "listing_special",
}

# A badge's fill: its colour at 15% over the row (style.css, .status-badge
# and .badge-*). Rows are bg-secondary (sections), bg-tertiary (even rows)
# and bg-highlight (row under the pointer).
BADGE_TINT = 0.15
BADGE_ROWS = ("bg_secondary", "bg_tertiary", "bg_highlight")


def rule_tokens(values: dict[str, str]) -> dict[str, str]:
    """
    Tokens set by rule from a preset's other colours, the same rule in every
    preset (PrUn included).

    danger_fill: the error colour is tuned to read as text on dark surfaces,
    which makes it too light to carry light text (PrUn: 2.9:1). The fill is
    the error colour darkened towards bg-primary by the least amount that
    lets text-primary read on it at 4.5:1.

    badge_text_*: a badge is its colour as text on a 15% tint of the same
    colour, which is lighter than the row behind it, so the colour that reads
    on the row may not read on the badge (PrUn out of stock: 3.3:1). The
    text is the badge colour lifted towards white (as APXM's
    criticalBadgeText does) by the least amount that reads at 4.5:1 on the
    tint over every row background a badge sits on. The tint and border keep
    the badge colour itself.

    border_input: a form field is a bg-tertiary box on a bg-secondary (or
    bg-primary) surface, both dark, and its subtle border was about 1.2:1
    against either, so the field had no visible edge. The border is
    border-strong lifted towards text-secondary by the least amount that
    gives 3:1 (WCAG 1.4.11, non-text contrast) against the field's fill and
    every surface a field sits on.
    """
    danger_fill = adjust_until_contrast(
        values["color_error"], values["bg_primary"], [values["text_primary"]], WCAG_AA_TEXT
    )
    tokens = {
        "danger_fill": danger_fill,
        "danger_fill_hover": interpolate(danger_fill, values["bg_primary"], DANGER_HOVER_STEP),
    }
    for badge_token, colour_token in BADGE_TEXT_FROM.items():
        colour = values[colour_token]
        tints = [interpolate(row, colour, BADGE_TINT) for row in (values[name] for name in BADGE_ROWS)]
        tokens[badge_token] = adjust_until_contrast(colour, "#ffffff", tints, WCAG_AA_TEXT)
    tokens["border_input"] = adjust_until_contrast(
        values["border_strong"],
        values["text_secondary"],
        [values["bg_primary"], values["bg_secondary"], values["bg_tertiary"]],
        WCAG_NON_TEXT,
    )
    return tokens


PRUN = ThemeTokens(**PRUN_COLOURS, **rule_tokens(PRUN_COLOURS))


def build_preset_tokens(core: dict[str, str]) -> ThemeTokens:
    """Complete a preset from its core colours using DERIVED_FROM and PrUn's fractions."""
    values = dict(core)
    for token, (start, end) in DERIVED_FROM.items():
        fraction = interpolation_fraction(getattr(PRUN, token), getattr(PRUN, start), getattr(PRUN, end))
        value = interpolate(values[start], values[end], fraction)
        backgrounds = [values[name] for name in MUST_READ_ON.get(token, ())]
        while fraction < 1 and any(contrast_ratio(value, bg) < WCAG_AA_TEXT for bg in backgrounds):
            fraction = min(1.0, fraction + 0.01)
            value = interpolate(values[start], values[end], fraction)
        values[token] = value
    return ThemeTokens(**values, **rule_tokens(values))


def apxm_core(bg: str, surface: str, accent: str, text: str, muted: str, highlight: str) -> dict[str, str]:
    """
    Map APXM's six core colours onto PrUnderground's tokens. APXM's presets
    have one signature colour, so `highlight` is both the interactive and the
    brand accent.
    """
    return {
        "bg_primary": bg,
        "bg_secondary": surface,
        "border_medium": accent,
        "text_primary": text,
        "text_secondary": muted,
        "accent_primary": highlight,
        "accent_brand": highlight,
    }


def status_and_feedback(ok: str, low: str, out: str, mto: str, unlimited: str) -> dict[str, str]:
    """
    Stock status colours. Feedback follows status so the two never disagree,
    and the special-listing badge takes the "good" green.
    """
    return {
        "status_ok": ok,
        "status_low": low,
        "status_out": out,
        "status_mto": mto,
        "status_unlimited": unlimited,
        "color_success": ok,
        "color_warning": low,
        "color_error": out,
        "color_info": unlimited,
        "listing_special": ok,
    }


# APXM's STATUS_STANDARD (statusOk, statusWarning, statusCritical, statusSurplus).
# APXM has no made-to-order state, so these presets keep PrUn's purple.
STATUS_STANDARD = status_and_feedback(
    ok="#22c55e", low="#f59e0b", out="#f05151", mto=PRUN.status_mto, unlimited="#4186f6"
)

# Okabe-Ito: hues that stay distinct under deuteranopia and protanopia.
STATUS_OKABE_ITO = status_and_feedback(
    ok="#009e73", low="#f0e442", out="#d66105", mto="#cc79a7", unlimited="#56b4e9"
)

# DryDock and CRT muted text is APXM's lifted by the least lightness that
# reads at 4.5:1 on bg-tertiary, a surface APXM does not have
# (DryDock #8a8a8a -> #8c8c8c, CRT #5f9f5f -> #61a161). Their surfaces are
# also a touch lighter than PrUn's, so PrUn's purple is lifted the same way
# to read on them.
DRYDOCK = build_preset_tokens(
    apxm_core("#0a0a0a", "#1c1c1c", "#363636", "#e0e0e0", "#8c8c8c", "#ff8c00")
    | STATUS_STANDARD
    | {"status_mto": "#ac68c8"}
)
CRT = build_preset_tokens(
    apxm_core("#050a05", "#102610", "#1f4a1f", "#ccffcc", "#61a161", "#33ff33")
    | STATUS_STANDARD
    | {"status_mto": "#b06eca"}
)
VIVID = build_preset_tokens(
    apxm_core("#08080f", "#18182a", "#2c2c4a", "#f0f0f0", "#9090b0", "#ff6644") | STATUS_STANDARD
)
COLORBLIND = build_preset_tokens(
    apxm_core("#0a0a0a", "#1c1c1c", "#36363e", "#e0e0e0", "#909090", "#0088ff") | STATUS_OKABE_ITO
)

DEFAULT_THEME_ID = "prun"

# Display order in the picker; ids and names match APXM's.
PRESETS: tuple[ThemePreset, ...] = (
    ThemePreset("prun", "PrUn", PRUN),
    ThemePreset("drydock", "DryDock", DRYDOCK),
    ThemePreset("crt", "CRT", CRT),
    ThemePreset("vivid", "Vivid", VIVID),
    ThemePreset("colorblind", "Colorblind", COLORBLIND),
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
