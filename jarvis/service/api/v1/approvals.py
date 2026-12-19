from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException

from jarvis.engine.facade import Jarvis
from jarvis.engine.policy.confirm import CONFIRM_TOKENS
from jarvis.service.deps import get_jarvis

router = APIRouter(prefix="/approvals", tags=["Approvals"])


@router.post("/{approval_id}/confirm-token")
def mint_confirm_token(
    approval_id: str,
    x_jarvis_pairing: Optional[str] = Header(None, description="HMAC-SHA256(desktop pairing key, approval id)"),
    jarvis: Jarvis = Depends(get_jarvis),
):
    """Mint a single-use ConfirmToken for an on-screen-only approval (paired desktop only).

    Send it back as `X-Jarvis-Confirm` with the APPROVED decision. 403 without a valid
    pairing proof; 400 if the approval is resolved or doesn't need on-screen confirmation.
    """
    try:
        token = jarvis.mint_confirm_token(approval_id, x_jarvis_pairing)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"approval_id": approval_id, "confirm_token": token, "expires_in": int(CONFIRM_TOKENS.ttl)}
