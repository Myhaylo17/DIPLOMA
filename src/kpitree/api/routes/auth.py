"""Sign-in: ``/auth/*`` (ADR-0028). No answer ever holds a code or a token."""

from __future__ import annotations

from typing import Annotated, Any, Literal, NoReturn

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from kpitree.api.errors import ERROR_RESPONSES, ApiError, ErrorResponse
from kpitree.api.visitor import OAUTH, OTP, Auth, Cookies, VisitDep, Visitor, client_ip
from kpitree.auth.errors import AuthError
from kpitree.auth.service import CODE_LENGTH, CODE_LIFE
from kpitree.auth.store import User

router = APIRouter(prefix="/auth", tags=["auth"], responses=ERROR_RESPONSES)
_STATUS = {
    "invalid_email": 422,
    "invalid_code": 422,
    "code_expired": 422,
    "otp_rate_limited": 429,
    "email_not_sent": 502,
    "unknown_provider": 404,
}


class AuthProvider(BaseModel):
    """One way to sign in."""

    id: Literal["google", "facebook", "email_otp"]
    label: str
    kind: Literal["oauth", "otp"]


class AuthProviders(BaseModel):
    """The ways to sign in that this server is set up for.

    ``email_delivery`` is ``console`` when no mail service is set: the code is then in the log.
    """

    providers: list[AuthProvider]
    email_delivery: Literal["email", "console"]
    resend_after_seconds: int
    code_length: int


class UserOut(BaseModel):
    """The user who is signed in."""

    id: str
    email: str | None
    email_verified: bool
    display_name: str | None
    avatar_url: str | None


class Me(BaseModel):
    """The user, or ``null`` for a guest."""

    user: UserOut | None


class OtpRequest(BaseModel):
    """Who wants a code."""

    email: str = Field(min_length=3, max_length=320)


class OtpSent(BaseModel):
    """A code is on its way. The answer is the same for a known and a new address."""

    email: str
    expires_in_seconds: int
    resend_after_seconds: int


class OtpVerify(OtpRequest):
    """An address and the code that was sent to it."""

    code: str = Field(pattern=rf"^[0-9]{{{CODE_LENGTH}}}$")


def _user_out(user: User | None) -> UserOut | None:
    if user is None:
        return None
    return UserOut(
        id=user.id,
        email=user.email,
        email_verified=user.email_verified,
        display_name=user.display_name,
        avatar_url=user.avatar_url,
    )


def _refuse(exc: AuthError) -> NoReturn:
    details: dict[str, Any] = {}
    headers = {}
    if exc.retry_after is not None:
        details["retry_after_seconds"] = exc.retry_after
        headers["Retry-After"] = str(exc.retry_after)
    if exc.attempts_left is not None:
        details["attempts_left"] = exc.attempts_left
    raise ApiError(
        _STATUS[exc.code], exc.code, exc.message, details=details or None, headers=headers
    ) from exc


def _errors(**texts: str) -> dict[int | str, dict[str, Any]]:
    return {int(k[1:]): {"model": ErrorResponse, "description": text} for k, text in texts.items()}


Provider = Annotated[str, Path(description="Provider id of `GET /auth/providers`.")]


@router.get("/providers", operation_id="auth_providers", response_model=AuthProviders)
def auth_providers(auth: Auth) -> AuthProviders:
    """The ways to sign in that are set up."""
    listed = [AuthProvider(id=p.id, label=p.label, kind="oauth") for p in auth.providers.values()]
    return AuthProviders(
        providers=[*listed, AuthProvider(id="email_otp", label="Email", kind="otp")],
        email_delivery=auth.sender.delivery,
        resend_after_seconds=auth.cfg.otp_resend_seconds,
        code_length=CODE_LENGTH,
    )


@router.get("/me", operation_id="auth_me", response_model=Me)
def auth_me(visitor: Visitor, response: Response) -> Me:
    """Who is signed in; ``null`` for a guest, which is not an error."""
    response.headers["Cache-Control"] = "private, no-store"
    return Me(user=_user_out(visitor))


@router.post(
    "/otp/request",
    operation_id="auth_otp_request",
    response_model=OtpSent,
    status_code=202,
    responses=_errors(_429="Too many codes were asked for", _502="The mail service failed"),
)
def otp_request(
    body: OtpRequest, request: Request, response: Response, auth: Auth, cookies: Cookies
) -> OtpSent:
    """Send a six-digit code to an address. It works only in the browser that asked for it."""
    try:
        email, asked = auth.request_code(body.email, client_ip(request), request.cookies.get(OTP))
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_otp(response, asked)
    return OtpSent(
        email=email,
        expires_in_seconds=int(CODE_LIFE.total_seconds()),
        resend_after_seconds=auth.cfg.otp_resend_seconds,
    )


@router.post("/otp/verify", operation_id="auth_otp_verify", response_model=Me)
def otp_verify(
    body: OtpVerify,
    request: Request,
    response: Response,
    auth: Auth,
    visit: VisitDep,
    cookies: Cookies,
) -> Me:
    """Sign in with the code; the first time this creates the account."""
    try:
        user = auth.verify_code(body.email, body.code, request.cookies.get(OTP))
    except AuthError as exc:
        _refuse(exc)
    agent = request.headers.get("user-agent")
    cookies.keep(request, response, auth.sign_in(user, visit, agent, client_ip(request)))
    cookies.forget_otp(response)
    return Me(user=_user_out(user))


@router.post("/logout", operation_id="auth_logout", status_code=204, response_class=Response)
def logout(
    request: Request, response: Response, auth: Auth, visit: VisitDep, cookies: Cookies
) -> None:
    """End the session of this browser. For a guest nothing happens."""
    auth.sign_out(visit)
    cookies.forget(request, response)


@router.get(
    "/oauth/{provider}/start",
    operation_id="auth_oauth_start",
    status_code=302,
    response_class=RedirectResponse,
)
def oauth_start(
    provider: Provider,
    auth: Auth,
    cookies: Cookies,
    next: Annotated[str | None, Query(description="Page to return to.", max_length=4000)] = None,
) -> Response:
    """Send the browser to the provider."""
    try:
        url, cookie = auth.start_oauth(provider, next)
    except AuthError as exc:
        _refuse(exc)
    response = RedirectResponse(url, status_code=302, headers={"Cache-Control": "no-store"})
    cookies.keep_oauth(response, cookie)
    return response


@router.get(
    "/oauth/{provider}/callback",
    operation_id="auth_oauth_callback",
    status_code=302,
    response_class=RedirectResponse,
)
def oauth_callback(
    provider: Provider,
    request: Request,
    auth: Auth,
    visit: VisitDep,
    cookies: Cookies,
    state: str = "",
    code: str = "",
    error: str = "",
) -> Response:
    """The provider sends the browser back here. Ends on a page of the application either way."""
    user, path = auth.finish_oauth(provider, request.cookies.get(OAUTH), state, code, error)
    response = RedirectResponse(
        f"{auth.cfg.public_url}{path}",
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    cookies.forget_oauth(response)
    if user is not None:
        agent = request.headers.get("user-agent")
        cookies.keep(request, response, auth.sign_in(user, visit, agent, client_ip(request)))
    return response
