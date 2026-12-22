from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.models.user import User
from backend.app.schemas.order import OrderPreviewResponse
from backend.app.services.cart_service import CartError
from backend.app.services.order_preview import create_order_preview


router = APIRouter(prefix="/api/orders", tags=["orders"])


@router.post("/preview", response_model=OrderPreviewResponse)
def preview_order(
    db: Annotated[Session, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrderPreviewResponse:
    try:
        return create_order_preview(db, current_user)
    except CartError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from None
