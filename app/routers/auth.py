import logging
from fastapi import APIRouter, Depends, HTTPException, Request, Form
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import func
from sqlalchemy.orm import Session
from typing import Optional
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired

from ..database import get_db
from ..models import User
from ..fio_client import FIOClient, FIOAuthError, FIOError
from ..audit import log_audit, AuditAction
from ..csrf import verify_csrf, get_cookie_settings
from ..display_flags import is_htmx_request, redirect_to, with_display_flags
from ..template_utils import render_template
from ..encryption import encrypt_api_key, decrypt_api_key, ApiKeyDecryptionError
from ..rate_limit import limiter
from ..secret_config import require_secret
from ..services.telemetry import increment_stat, Metrics
from ..clock import utc_now
from ..themes import THEME_IDS

logger = logging.getLogger(__name__)

router = APIRouter()

# Session cookie configuration
SESSION_SECRET = require_secret("SESSION_SECRET")
SESSION_MAX_AGE = 30 * 24 * 60 * 60  # 30 days in seconds
session_serializer = URLSafeTimedSerializer(SESSION_SECRET, salt="session")


def sign_session(user: User) -> str:
    """
    Create a signed session token for a user.

    The token carries the user's current session_version so that every token
    issued before a logout stops working (see get_current_user).
    """
    return session_serializer.dumps(
        {"user_id": user.id, "session_version": user.session_version}
    )


def verify_session(token: str) -> Optional[dict]:
    """
    Verify a signed session token and return its payload.
    Returns None if token is invalid or expired.
    """
    try:
        return session_serializer.loads(token, max_age=SESSION_MAX_AGE)
    except SignatureExpired:
        logger.debug("Session token expired")
        return None
    except BadSignature:
        logger.warning("Invalid session signature detected")
        return None
    except Exception as e:
        logger.warning(f"Session verification error: {e}")
        return None


def find_user_by_fio_username(db: Session, fio_username: str) -> User | None:
    """
    Find a user by FIO username, ignoring case.

    This is an exact comparison on purpose. A LIKE match would treat "_" and
    "%" in the typed name as wildcards and could return someone else's account.
    """
    return (
        db.query(User)
        .filter(func.lower(User.fio_username) == fio_username.lower())
        .first()
    )


async def require_key_owned_by(client: FIOClient, fio_username: str) -> None:
    """
    Prove that the API key held by `client` belongs to `fio_username`.

    Logging in as an account requires the requester to hold that account's own
    key. Raises FIOAuthError if FIO says the key belongs to anyone else.
    """
    key_owner = await client.get_key_owner()
    if key_owner.lower() != fio_username.lower():
        logger.warning(
            f"API key owner mismatch: key belongs to {key_owner!r}, "
            f"login attempted as {fio_username!r}"
        )
        raise FIOAuthError("That API key does not belong to this FIO account.")


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request) -> HTMLResponse:
    """Show the login page - just asks for username first."""
    return render_template(
        request,
        "auth/login.html",
        {"request": request, "title": "Login", "step": "username"},
    )


@router.post("/check-user")
@limiter.limit("10/minute")
async def check_user(
    request: Request,
    fio_username: str = Form(...),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """
    Step 1: Check if user exists, then prompt for API key.
    Always requires the user to provide their API key to authenticate.
    """
    await verify_csrf(request, csrf_token)
    fio_username = fio_username.strip()

    existing_user = find_user_by_fio_username(db, fio_username)

    return render_template(
        request,
        "auth/login.html",
        {
            "request": request,
            "title": "Connect with FIO",
            "step": "api_key",
            "fio_username": fio_username,
            "is_new_user": existing_user is None,
        },
    )


@router.post("/connect")
@limiter.limit("10/minute")
async def connect_fio(
    request: Request,
    fio_username: str = Form(...),
    fio_api_key: str = Form(...),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    """
    Step 2: Verify API key and create/update user.
    """
    await verify_csrf(request, csrf_token)
    fio_username = fio_username.strip()

    # Verify the API key with FIO
    client = FIOClient(api_key=fio_api_key)

    try:
        await require_key_owned_by(client, fio_username)
        # Fetch user info for company details
        user_info = await client.get_user_info(fio_username)
    except FIOAuthError as e:
        return render_template(
            request,
            "auth/login.html",
            {
                "request": request,
                "title": "Connect with FIO",
                "step": "api_key",
                "error": str(e),
                "fio_username": fio_username,
            },
            status_code=400,
        )
    except FIOError as e:
        return render_template(
            request,
            "auth/login.html",
            {
                "request": request,
                "title": "Connect with FIO",
                "step": "api_key",
                "error": f"FIO API error: {e}",
                "fio_username": fio_username,
            },
            status_code=400,
        )
    except Exception as e:
        logger.error(f"Unexpected error connecting to FIO for {fio_username}: {e}")
        return render_template(
            request,
            "auth/login.html",
            {
                "request": request,
                "title": "Connect with FIO",
                "step": "api_key",
                "error": "Could not connect to FIO. Please check your API key and try again.",
                "fio_username": fio_username,
            },
            status_code=400,
        )
    finally:
        await client.close()

    # Extract company info from user data
    company_code = user_info.get("CompanyCode") if user_info else None
    company_name = user_info.get("CompanyName") if user_info else None

    # Check if user exists
    existing_user = find_user_by_fio_username(db, fio_username)

    if existing_user:
        # Update existing user (encrypt API key before storing)
        existing_user.fio_api_key = encrypt_api_key(fio_api_key)
        if company_code:
            existing_user.company_code = company_code
        if company_name:
            existing_user.company_name = company_name
        db.commit()
        user = existing_user
        log_audit(db, AuditAction.USER_LOGIN, user_id=user.id, details={"reconnected": True})
        increment_stat(db, Metrics.LOGINS)
        increment_stat(db, Metrics.ACTIVE_USERS_DAILY)
    else:
        # Create new user (encrypt API key before storing)
        user = User(
            fio_username=fio_username,
            fio_api_key=encrypt_api_key(fio_api_key),
            company_code=company_code,
            company_name=company_name,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
        log_audit(db, AuditAction.USER_LOGIN, user_id=user.id, details={"new_user": True})
        increment_stat(db, Metrics.LOGINS)
        increment_stat(db, Metrics.ACTIVE_USERS_DAILY)

    # Store signed session token
    response = redirect_to(request, "/dashboard")
    settings = get_cookie_settings(request)
    response.set_cookie(
        key="session",
        value=sign_session(user),
        httponly=True,
        max_age=SESSION_MAX_AGE,
        **settings,  # samesite and secure
    )
    return response


@router.get("/account", response_class=HTMLResponse)
async def account_page(
    request: Request,
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Show account settings and stored info."""
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    # Mask the API key for display (show first 8 and last 4 chars)
    # Decrypt first since it's stored encrypted
    masked_key = None
    if user.fio_api_key:
        try:
            key = decrypt_api_key(user.fio_api_key)
        except ApiKeyDecryptionError:
            masked_key = "unreadable - please enter your API key again"
        else:
            if len(key) > 12:
                masked_key = f"{key[:8]}...{key[-4:]}"
            else:
                masked_key = "****"

    return render_template(
        request,
        "auth/account.html",
        {
            "request": request,
            "title": "Account Settings",
            "user": user,
            "current_user": user,
            "masked_key": masked_key,
        },
    )


@router.post("/refresh-key")
@limiter.limit("10/minute")
async def refresh_api_key(
    request: Request,
    fio_api_key: str = Form(...),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    """Update the stored API key."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    # Verify the new key works
    client = FIOClient(api_key=fio_api_key)
    try:
        await require_key_owned_by(client, user.fio_username)
        user_info = await client.get_user_info(user.fio_username)

        # Update user record (encrypt API key before storing)
        user.fio_api_key = encrypt_api_key(fio_api_key)
        if user_info:
            if user_info.get("CompanyCode"):
                user.company_code = user_info["CompanyCode"]
            if user_info.get("CompanyName"):
                user.company_name = user_info["CompanyName"]
        db.commit()

        log_audit(db, AuditAction.API_KEY_UPDATED, user_id=user.id)

        return redirect_to(request, "/auth/account?updated=1")
    except FIOAuthError as e:
        return render_template(
            request,
            "auth/account.html",
            {
                "request": request,
                "title": "Account Settings",
                "user": user,
                "current_user": user,
                "masked_key": f"{fio_api_key[:8]}..." if len(fio_api_key) > 8 else "****",
                "error": str(e),
            },
            status_code=400,
        )
    except Exception as e:
        logger.error(f"Unexpected error refreshing API key for {user.fio_username}: {e}")
        return render_template(
            request,
            "auth/account.html",
            {
                "request": request,
                "title": "Account Settings",
                "user": user,
                "current_user": user,
                "masked_key": f"{fio_api_key[:8]}..." if len(fio_api_key) > 8 else "****",
                "error": "Could not connect to FIO. Please try again.",
            },
            status_code=400,
        )
    finally:
        await client.close()


@router.post("/update-contact")
async def update_contact_info(
    request: Request,
    managing_director: Optional[str] = Form(None),
    discord_username: Optional[str] = Form(None),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """Update the user's contact information (MD name and Discord username)."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    # Clean and validate managing_director
    if managing_director and managing_director.strip():
        user.managing_director = managing_director.strip()[:100]
    else:
        user.managing_director = None

    # Clean and validate discord_username
    if discord_username and discord_username.strip():
        user.discord_username = discord_username.strip()[:32]
    else:
        user.discord_username = None

    db.commit()

    return redirect_to(request, "/auth/account?contact_updated=1")


@router.post("/update-discord-template")
async def update_discord_template(
    request: Request,
    discord_template: Optional[str] = Form(None),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    """Update the user's Discord template."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)

    # Validate template if provided
    if discord_template and discord_template.strip():
        from ..services.discord_format import validate_template
        is_valid, error = validate_template(discord_template)
        if not is_valid:
            return render_template(
                request,
                "auth/account.html",
                {
                    "request": request,
                    "title": "Account Settings",
                    "user": user,
                    "current_user": user,
                    "masked_key": None,
                    "error": f"Invalid template: {error}",
                },
                status_code=400,
            )
        user.discord_template = discord_template.strip()
    else:
        user.discord_template = None  # Reset to default

    db.commit()

    return redirect_to(request, "/auth/account?template_updated=1")


@router.post("/update-theme")
async def update_theme(
    request: Request,
    color_palette: Optional[str] = Form(None),
    tile_style: Optional[str] = Form(None),
    ui_theme: Optional[str] = Form(None),
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """Update the user's appearance preferences (UI theme, color palette and/or tile style)."""
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if not user:
        return JSONResponse({"ok": False, "error": "Not authenticated"}, status_code=401)

    # Allowed values
    valid_palettes = {"refined-prun", "prun-default", "high-contrast", "monochrome"}
    valid_styles = {"filled", "lite"}

    # Validate and update color_palette if provided
    if color_palette is not None:
        if color_palette not in valid_palettes:
            return JSONResponse(
                {"ok": False, "error": f"Invalid color_palette: {color_palette}"},
                status_code=400
            )
        user.color_palette = color_palette

    # Validate and update tile_style if provided
    if tile_style is not None:
        if tile_style not in valid_styles:
            return JSONResponse(
                {"ok": False, "error": f"Invalid tile_style: {tile_style}"},
                status_code=400
            )
        user.tile_style = tile_style

    # Validate and update ui_theme if provided
    if ui_theme is not None:
        if ui_theme not in THEME_IDS:
            return JSONResponse(
                {"ok": False, "error": f"Invalid ui_theme: {ui_theme}"},
                status_code=400
            )
        user.ui_theme = ui_theme

    db.commit()

    return JSONResponse({"ok": True})


@router.post("/preview-discord-template", response_class=HTMLResponse)
async def preview_discord_template(
    request: Request,
    discord_template: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> HTMLResponse:
    """Render a preview of the Discord template with the user's listings."""
    user = get_current_user(request, db)
    if not user:
        return HTMLResponse("<div class='preview-error'>Not logged in</div>", status_code=401)

    from sqlalchemy import or_
    from ..services.discord_format import render_discord

    # Get user's active listings for preview (not expired)
    from ..models import Listing
    now = utc_now()
    listings = db.query(Listing).filter(
        Listing.user_id == user.id,
        or_(Listing.expires_at.is_(None), Listing.expires_at > now)
    ).all()

    # Use provided template or default
    template = discord_template.strip() if discord_template and discord_template.strip() else None

    # Temporarily set user's template for rendering
    original_template = user.discord_template
    user.discord_template = template

    # Get base URL for profile link
    base_url = str(request.base_url).rstrip("/")

    try:
        preview_text = render_discord(user, listings, base_url)
    finally:
        # Restore original template (don't save to DB)
        user.discord_template = original_template

    # Return as preformatted text in a preview container
    # Escape HTML but preserve newlines
    import html
    escaped = html.escape(preview_text)
    formatted = escaped.replace("\n", "<br>")

    return HTMLResponse(f'<div class="discord-preview-content">{formatted}</div>')


@router.post("/logout")
async def logout(
    request: Request,
    csrf_token: str = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    """
    Log out the current user on every device.

    Bumping session_version invalidates all of the user's existing session
    tokens, not just the cookie in this browser. A session token is otherwise
    valid for 30 days wherever a copy of it exists.
    """
    await verify_csrf(request, csrf_token)
    user = get_current_user(request, db)
    if user:
        user.session_version += 1
        db.commit()
        log_audit(db, AuditAction.USER_LOGOUT, user_id=user.id)

    response = redirect_to(request, "/")
    # The deletion must carry the same SameSite/Secure attributes the cookie
    # was set with, or browsers ignore it inside the cross-site APEX iframe.
    response.delete_cookie(key="session", httponly=True, **get_cookie_settings(request))
    return response


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User | None:
    """Get the current logged-in user from the signed session cookie."""
    session_token = request.cookies.get("session")
    if not session_token:
        return None

    session = verify_session(session_token)
    if not session or not session.get("user_id"):
        return None

    user_id = session["user_id"]
    try:
        user = db.query(User).filter(User.id == user_id).first()
    except Exception as e:
        logger.error(f"Database error looking up user {user_id}: {e}")
        return None

    # A token from before the user's last logout carries an older version.
    if user is None or session.get("session_version") != user.session_version:
        return None
    return user


def login_required(request: Request) -> HTTPException:
    """
    The answer to a request that needs a logged-in user and has none. Raise it.

    A page load or form post gets a 303 to the login page. An HTMX request
    gets an empty 204 with an HX-Redirect header instead: HTMX's XHR would
    follow a 303 and swap the whole login page, navbar included, into a table
    body or status span, whereas HX-Redirect makes HTMX navigate the page.
    Both keep the page's display flags (embed mode).
    """
    login_url = with_display_flags(request, "/auth/login")
    if is_htmx_request(request):
        return HTTPException(status_code=204, headers={"HX-Redirect": login_url})
    return HTTPException(status_code=303, headers={"Location": login_url})


def require_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Require a logged-in user; send anyone else to the login page."""
    user = get_current_user(request, db)
    if not user:
        raise login_required(request)
    return user
