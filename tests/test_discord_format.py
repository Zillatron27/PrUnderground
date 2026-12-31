"""The Discord copy text: one line per listing, grouped by location."""

from sqlalchemy.orm import Session

from app.models import PriceType
from app.services.discord_format import render_listings_by_location

from .conftest import add_listing, make_user


def test_each_price_type_is_written_as_players_see_it(db: Session) -> None:
    user = make_user(db, "alice")
    listings = [
        add_listing(db, user, material_ticker="AL", quantity=1200, location="Moria Station",
                    price_type=PriceType.ABSOLUTE, price_value=1500.4),
        add_listing(db, user, material_ticker="BE", location="Moria Station",
                    price_type=PriceType.ABSOLUTE, price_value=None),
        add_listing(db, user, material_ticker="C", quantity=5, location="Moria Station",
                    price_type=PriceType.CX_RELATIVE, price_value=-10, price_exchange="NC1"),
        add_listing(db, user, material_ticker="DW", location="Moria Station",
                    price_type=PriceType.CX_RELATIVE, price_value=2500,
                    price_exchange="IC1", price_cx_is_absolute=True),
        add_listing(db, user, material_ticker="FE", location="Moria Station",
                    price_type=PriceType.CX_RELATIVE, price_value=None),
        add_listing(db, user, material_ticker="RAT", location="Hortus Station",
                    price_type=PriceType.CONTACT_ME),
    ]

    assert render_listings_by_location(listings) == (
        "**Moria Station:**\n"
        "• AL × 1,200 @ 1,500.4/u\n"
        "• BE @ Contact me\n"
        "• C × 5 @ CX.NC1-10%\n"
        "• DW @ CX.IC1+2,500\n"
        "• FE @ CX price\n"
        "\n"
        "**Hortus Station:**\n"
        "• RAT @ Contact me"
    )
