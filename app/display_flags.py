"""
Display flags (embed, narrow, chrome) carried from page to page.

The site runs inside the game client's iframe as `?embed=1`. Those flags live
only in the URL, so every redirect and every page rendered in answer to a form
POST must carry them forward, or the iframe falls back to the full site.
"""

from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from starlette.datastructures import QueryParams
from starlette.responses import RedirectResponse

DISPLAY_FLAG_NAMES = ("embed", "narrow", "chrome")
DISPLAY_FLAG_VALUES = {"0", "1"}


def is_htmx_request(request: Request) -> bool:
    """True for a request HTMX made from inside a page, rather than a page load."""
    return request.headers.get("HX-Request") == "true"


def _known_flags(params: QueryParams) -> dict[str, str]:
    """Only the known flag names, and only with the values "0" or "1"."""
    return {
        name: params[name]
        for name in DISPLAY_FLAG_NAMES
        if params.get(name) in DISPLAY_FLAG_VALUES
    }


def _same_host_referer_query(request: Request) -> QueryParams:
    """The query string of the Referer, or an empty one if it is from another host."""
    referer = request.headers.get("referer")
    if not referer:
        return QueryParams("")
    parts = urlsplit(referer)
    if parts.netloc.lower() != request.url.netloc.lower():
        return QueryParams("")
    return QueryParams(parts.query)


def carried_display_flags(request: Request) -> dict[str, str]:
    """
    The display flags the page answering this request should keep.

    A page load (a GET that is not HTMX) carries its flags in its own URL.
    A form POST or an HTMX call goes to a fixed endpoint whose URL has none,
    so for those, when their own URL carries no flags, the flags are read from
    the page that made the request: the Referer, if it is on this same host.

    The Referer is client-controlled. It is read for the three display flags
    only, each limited to "0" or "1", and nothing else in it is ever used: at
    worst a forged Referer changes how a page is laid out for the client that
    forged it.
    """
    own_flags = _known_flags(request.query_params)
    is_page_load = request.method in ("GET", "HEAD") and not is_htmx_request(request)
    if own_flags or is_page_load:
        return own_flags
    return _known_flags(_same_host_referer_query(request))


def with_display_flags(request: Request, url: str) -> str:
    """
    `url` with this request's carried display flags added to its query.

    Parameters already on `url` are kept, and a flag `url` sets itself wins.
    """
    flags = carried_display_flags(request)
    if not flags:
        return url
    parts = urlsplit(url)
    query = parse_qsl(parts.query, keep_blank_values=True)
    names_in_url = {name for name, _ in query}
    query.extend((name, value) for name, value in flags.items() if name not in names_in_url)
    return urlunsplit(parts._replace(query=urlencode(query)))


def redirect_to(request: Request, url: str) -> RedirectResponse:
    """A 303 See Other to `url` that keeps the page's display flags."""
    return RedirectResponse(url=with_display_flags(request, url), status_code=303)
