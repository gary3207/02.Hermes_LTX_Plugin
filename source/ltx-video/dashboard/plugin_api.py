"""Read only the LTX form snapshots served to the Desktop SDK card."""
import json
import re

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse
from hermes_constants import get_hermes_home

router = APIRouter()


@router.get("/forms/{form_id}")
def read_form(form_id: str):
    if re.fullmatch(r"[0-9a-f]{32}", form_id):
        path = get_hermes_home() / "ltx-video" / f"form-{form_id}.json"
        try:
            if path.is_file() and not path.is_symlink():
                data = json.loads(path.read_text(encoding="utf-8"))
                return JSONResponse(data, headers={"Cache-Control": "no-store"})
        except (OSError, ValueError):
            pass
    raise HTTPException(status_code=404, detail="LTX form not found")
