from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.app.auth.security import (
    ACCESS_TOKEN_EXPIRE_SECONDS,
    create_access_token,
    hash_password,
    verify_password,
)
from backend.app.auth.dependencies import get_current_user
from backend.app.database import get_db
from backend.app.models.order_confirmation import OrderConfirmation
from backend.app.models.user import User
from backend.app.schemas.user import (
    TokenResponse,
    UserLogin,
    UserProfileResponse,
    UserProfileUpdate,
    UserResponse,
    UserSignup,
)


router = APIRouter(prefix="/api/auth", tags=["auth"])
_ORDER_RELEVANT_PROFILE_FIELDS = frozenset({"diet", "allergens", "budget", "city"})


def _profile_field_changed(user: User, field_name: str, new_value: object) -> bool:
    current_value = getattr(user, field_name)
    if field_name == "allergens":
        current_set = {
            item.strip().casefold() for item in (current_value or []) if isinstance(item, str)
        }
        new_set = {
            item.strip().casefold() for item in (new_value or []) if isinstance(item, str)
        }
        return current_set != new_set
    if field_name == "city" and isinstance(current_value, str) and isinstance(new_value, str):
        return current_value.strip().casefold() != new_value.strip().casefold()
    return current_value != new_value


@router.post(
    "/signup",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
def signup(payload: UserSignup, db: Session = Depends(get_db)) -> UserResponse:
    existing_user = db.scalar(
        select(User).where(func.lower(User.email) == payload.email)
    )
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        )

    user = User(
        name=payload.name,
        email=payload.email,
        password_hash=hash_password(payload.password),
        city=payload.city,
        diet=payload.diet,
        allergens=payload.allergens,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        ) from None

    db.refresh(user)
    return user


@router.post("/login", response_model=TokenResponse)
def login(payload: UserLogin, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.scalar(select(User).where(func.lower(User.email) == payload.email))
    if (
        user is None
        or not verify_password(payload.password, user.password_hash)
        or not user.is_active
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return TokenResponse(
        access_token=create_access_token(user.id),
        expires_in=ACCESS_TOKEN_EXPIRE_SECONDS,
    )


@router.get("/me", response_model=UserProfileResponse)
def get_profile(
    current_user: User = Depends(get_current_user),
) -> UserProfileResponse:
    return current_user


@router.patch("/me", response_model=UserProfileResponse)
def update_profile(
    payload: UserProfileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> UserProfileResponse:
    fields = payload.model_fields_set
    for field_name in fields:
        if getattr(payload, field_name) is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{field_name} cannot be null",
            )

    if not fields:
        return current_user

    # Lock the user row first (matching cart/order lock order) so profile updates
    # and confirmation invalidation execute atomically in one transaction.
    locked_user = db.scalar(
        select(User)
        .where(User.id == current_user.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_user is None or not locked_user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    invalidate_confirmations = False
    for field_name in fields:
        value = getattr(payload, field_name)
        if field_name in _ORDER_RELEVANT_PROFILE_FIELDS and _profile_field_changed(
            locked_user, field_name, value
        ):
            invalidate_confirmations = True
        setattr(locked_user, field_name, value)

    if invalidate_confirmations:
        db.query(OrderConfirmation).filter(
            OrderConfirmation.user_id == locked_user.id,
            OrderConfirmation.invalidated.is_(False),
            OrderConfirmation.used.is_(False),
        ).update({OrderConfirmation.invalidated: True}, synchronize_session=False)

    db.commit()
    db.refresh(locked_user)
    return locked_user
