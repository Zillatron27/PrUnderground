"""
Data import/export endpoints.
"""

import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile, File, Form
from fastapi.responses import JSONResponse, Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..csrf import verify_csrf
from ..services.json_io import (
    export_backup,
    import_json,
    get_export_filename,
    ImportMode,
)
from .auth import require_user

router = APIRouter(prefix="/data", tags=["data"])

# Largest import file accepted. A full backup of a busy seller is a few tens of
# KiB, so 1 MiB leaves ample room while bounding memory per request.
MAX_IMPORT_BYTES = 1024 * 1024


# --- Export Endpoints ---


@router.get("/export/backup")
async def export_backup_endpoint(
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    """Export full user backup (profile + listings) as JSON file."""
    user = require_user(request, db)

    data = export_backup(user)
    filename = get_export_filename("prunderground-backup", user.fio_username)

    return Response(
        content=json.dumps(data, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# --- Import Endpoints ---


@router.post("/import")
async def import_data_endpoint(
    request: Request,
    file: UploadFile = File(...),
    mode: str = Form("merge_update"),
    csrf_token: Optional[str] = Form(None),
    db: Session = Depends(get_db),
) -> JSONResponse:
    """
    Import data from JSON file.

    Mode options:
    - replace: Delete all existing listings, import new ones
    - merge_add: Only add listings for materials not already listed
    - merge_update: Update existing listings + add new ones
    """
    await verify_csrf(request, csrf_token)
    user = require_user(request, db)

    # Validate mode
    try:
        import_mode = ImportMode(mode)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Invalid mode: {mode}")

    # The multipart parser has already spooled the upload (to disk past its
    # in-memory threshold), so the declared size is checked first, and the
    # read is capped one byte past the limit so an upload that misreports its
    # size is still never read into memory whole.
    if file.size is not None and file.size > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Import file is larger than 1 MiB")
    content = await file.read(MAX_IMPORT_BYTES + 1)
    if len(content) > MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Import file is larger than 1 MiB")

    try:
        data = json.loads(content.decode("utf-8"))
    except json.JSONDecodeError as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON: {str(e)}")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Failed to read file: {str(e)}")

    if not isinstance(data, dict):
        raise HTTPException(status_code=400, detail="Invalid JSON: expected an object")

    result = import_json(data, user, db, import_mode)

    if not result.success:
        # detail keeps the message the account page shows; the rest of the
        # result rides along so a client can list the per-record errors.
        return JSONResponse(status_code=400, content={"detail": result.error, **result.to_dict()})

    return JSONResponse(content=result.to_dict())
