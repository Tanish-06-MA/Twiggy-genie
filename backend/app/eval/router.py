from decimal import Decimal
from uuid import uuid4

from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from backend.app.auth.security import (
    ACCESS_TOKEN_EXPIRE_SECONDS,
    create_access_token,
    hash_password,
)
from backend.app.database import get_db
from backend.app.models.user import User
from backend.app.schemas.user import EvaluationTokenRequest, EvaluationTokenResponse


router = APIRouter(prefix="/api/eval", tags=["evaluation"])


@router.post(
    "/token",
    response_model=EvaluationTokenResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_evaluation_token(
    payload: EvaluationTokenRequest,
    db: Session = Depends(get_db),
) -> EvaluationTokenResponse:
    user = User(
        name="Evaluation User",
        email=f"eval-{uuid4().hex}@evaluation.twiggy-genie.local",
        password_hash=hash_password(uuid4().hex),
        city=payload.city,
        diet=payload.diet,
        allergens=payload.allergens,
        budget=Decimal(payload.budget),
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    access_token = create_access_token(user.id)
    return EvaluationTokenResponse(
        token=access_token,
        access_token=access_token,
        expires_in=ACCESS_TOKEN_EXPIRE_SECONDS,
        user=user,
    )
