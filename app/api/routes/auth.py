from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import get_auth_service, get_current_user
from app.core.errors import error_responses
from app.models import User
from app.schemas.auth import LoginRequest, RefreshRequest, TokenPair, UserCreate, UserRead
from app.services.auth import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    responses=error_responses(409, 422),
    summary="Create an account",
)
async def register(
    payload: UserCreate, service: AuthService = Depends(get_auth_service)
) -> UserRead:
    return await service.register(payload)


@router.post(
    "/login",
    response_model=TokenPair,
    responses=error_responses(401, 422, 429),
    summary="Exchange email + password for an access/refresh token pair",
)
async def login(
    payload: LoginRequest,
    request: Request,
    service: AuthService = Depends(get_auth_service),
) -> TokenPair:
    client_ip = request.client.host if request.client else "unknown"
    return await service.login(payload, client_ip=client_ip)


@router.post(
    "/refresh",
    response_model=TokenPair,
    responses=error_responses(401, 422),
    summary="Rotate a refresh token (the old one becomes invalid)",
)
async def refresh(
    payload: RefreshRequest, service: AuthService = Depends(get_auth_service)
) -> TokenPair:
    return await service.refresh(payload.refresh_token)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(422),
    summary="Revoke the session that the refresh token belongs to",
)
async def logout(
    payload: RefreshRequest, service: AuthService = Depends(get_auth_service)
) -> Response:
    await service.logout(payload.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/logout-all",
    status_code=status.HTTP_204_NO_CONTENT,
    responses=error_responses(401),
    summary="Revoke every session of the current user",
)
async def logout_all(
    user: User = Depends(get_current_user),
    service: AuthService = Depends(get_auth_service),
) -> Response:
    await service.logout_all(user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/me",
    response_model=UserRead,
    responses=error_responses(401),
    summary="The authenticated user",
)
async def me(user: User = Depends(get_current_user)) -> UserRead:
    return UserRead.model_validate(user)
