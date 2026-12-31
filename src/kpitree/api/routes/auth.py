"""Sign-up and sign-in: ``/auth/*`` (ADR-0028, ADR-0029). No answer holds a code or a token."""

from __future__ import annotations

import logging
from typing import Annotated, Any, Literal, NoReturn
from urllib.parse import urlsplit

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from kpitree.api.errors import ERROR_RESPONSES, ApiError, ErrorResponse
from kpitree.api.visitor import (
    CODE_COOKIES,
    DEVICE,
    OAUTH,
    Auth,
    CookieJar,
    Cookies,
    VisitDep,
    Visitor,
    client_ip,
)
from kpitree.auth.errors import AuthError
from kpitree.auth.passwords import MAX_LENGTH, MIN_LENGTH
from kpitree.auth.service import CODE_LENGTH, CODE_LIFE, AuthService, Visit, with_error
from kpitree.auth.store import User

log = logging.getLogger("kpitree.auth")
router = APIRouter(prefix="/auth", tags=["auth"], responses=ERROR_RESPONSES)
_STATUS = {
    "invalid_email": 422,
    "invalid_code": 422,
    "code_expired": 422,
    "weak_password": 422,
    "invalid_credentials": 401,
    "sign_in_outdated": 401,
    "email_not_verified": 403,
    "otp_rate_limited": 429,
    "login_rate_limited": 429,
    "email_not_sent": 502,
    "unknown_provider": 404,
}


class AuthProvider(BaseModel):
    """One way to sign in."""

    id: Literal["google", "facebook", "email_otp"]
    label: str
    kind: Literal["oauth", "otp"]


class AuthProviders(BaseModel):
    """The ways to sign in that this server is set up for, next to an address and a password.

    ``email_delivery`` is ``console`` when no mail service is set: the code is then in the log.
    """

    providers: list[AuthProvider]
    email_delivery: Literal["email", "console"]
    resend_after_seconds: int
    code_length: int
    password_min_length: int
    password_max_length: int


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


# Longer than any password, because the length is only known after normalization.
Password = Annotated[SecretStr, Field(min_length=1, max_length=1024)]


class RegisterRequest(OtpRequest):
    """A new account. It exists once the code that is sent to the address comes back."""

    password: Password
    display_name: str | None = Field(default=None, max_length=120)


class LoginRequest(OtpRequest):
    """An address and its password."""

    password: Password


class PasswordReset(OtpVerify):
    """An address, the code that was sent to it, and the password from now on."""

    new_password: Password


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


def _sent(auth: AuthService, email: str) -> OtpSent:
    return OtpSent(
        email=email,
        expires_in_seconds=int(CODE_LIFE.total_seconds()),
        resend_after_seconds=auth.cfg.otp_resend_seconds,
    )


def _signed_in(
    request: Request,
    response: Response,
    auth: AuthService,
    visit: Visit,
    cookies: CookieJar,
    user: User,
) -> Me:
    """Begin the session of a user who has proven who it is."""
    agent = request.headers.get("user-agent")
    cookies.keep(request, response, auth.sign_in(user, visit, agent, client_ip(request)))
    return Me(user=_user_out(user))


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
        password_min_length=MIN_LENGTH,
        password_max_length=MAX_LENGTH,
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
        email, asked = auth.request_code(
            body.email, client_ip(request), cookies.read(request, CODE_COOKIES["otp_login"])
        )
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_code(response, "otp_login", asked)
    return _sent(auth, email)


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
        user = auth.verify_code(
            body.email, body.code, cookies.read(request, CODE_COOKIES["otp_login"])
        )
        me = _signed_in(request, response, auth, visit, cookies, user)
    except AuthError as exc:
        _refuse(exc)
    cookies.forget_code(response, "otp_login")
    return me


@router.post(
    "/register",
    operation_id="auth_register",
    response_model=OtpSent,
    status_code=202,
    responses=_errors(_429="Too many codes were asked for", _502="The mail service failed"),
)
def register(
    body: RegisterRequest, request: Request, response: Response, auth: Auth, cookies: Cookies
) -> OtpSent:
    """Begin a new account and send its code. The answer is the same for an address that has one;
    then the code gives that account the new password."""
    try:
        email, asked = auth.register(
            body.email,
            body.password.get_secret_value(),
            body.display_name,
            client_ip(request),
            cookies.read(request, CODE_COOKIES["register_verify"]),
        )
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_code(response, "register_verify", asked)
    return _sent(auth, email)


@router.post("/register/verify", operation_id="auth_register_verify", response_model=Me)
def register_verify(
    body: OtpVerify,
    request: Request,
    response: Response,
    auth: Auth,
    visit: VisitDep,
    cookies: Cookies,
) -> Me:
    """Confirm the address with the code; this makes the account and signs in."""
    try:
        user = auth.confirm(
            body.email, body.code, cookies.read(request, CODE_COOKIES["register_verify"])
        )
        me = _signed_in(request, response, auth, visit, cookies, user)
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_device(response, auth.device(user))
    cookies.forget_code(response, "register_verify")
    return me


@router.post(
    "/login",
    operation_id="auth_login",
    response_model=Me,
    responses=_errors(
        _401="The address or the password is wrong",
        _403="The registration was not confirmed with its code",
        _429="Too many wrong passwords",
    ),
)
def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    auth: Auth,
    visit: VisitDep,
    cookies: Cookies,
) -> Me:
    """Sign in with a password."""
    device = cookies.read(request, DEVICE)
    try:
        user = auth.login(body.email, body.password.get_secret_value(), client_ip(request), device)
        me = _signed_in(request, response, auth, visit, cookies, user)
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_device(response, auth.device(user))
    return me


@router.post(
    "/password/forgot",
    operation_id="auth_password_forgot",
    response_model=OtpSent,
    responses=_errors(_429="Too many codes were asked for"),
)
def password_forgot(
    body: OtpRequest, request: Request, response: Response, auth: Auth, cookies: Cookies
) -> OtpSent:
    """Send a code for a new password. Without an account nothing is sent, and the answer is the
    same."""
    try:
        email, asked = auth.forgot(
            body.email, client_ip(request), cookies.read(request, CODE_COOKIES["password_reset"])
        )
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_code(response, "password_reset", asked)
    return _sent(auth, email)


@router.post("/password/reset", operation_id="auth_password_reset", response_model=Me)
def password_reset(
    body: PasswordReset,
    request: Request,
    response: Response,
    auth: Auth,
    visit: VisitDep,
    cookies: Cookies,
) -> Me:
    """Set a new password with the code. All sessions end, and a new one begins here."""
    try:
        user = auth.reset(
            body.email,
            body.code,
            cookies.read(request, CODE_COOKIES["password_reset"]),
            body.new_password.get_secret_value(),
        )
        me = _signed_in(request, response, auth, visit, cookies, user)
    except AuthError as exc:
        _refuse(exc)
    cookies.keep_device(response, auth.device(user))
    cookies.forget_code(response, "password_reset")
    return me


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
    request: Request,
    auth: Auth,
    cookies: Cookies,
    next: Annotated[str | None, Query(description="Page to return to.", max_length=4000)] = None,
) -> Response:
    """Send the browser to the provider."""
    try:
        url, cookie = auth.start_oauth(provider, next)
    except AuthError as exc:
        _refuse(exc)
    # On this machine the ports are easily mixed up, and then the way back ends nowhere.
    opened, public = request.headers.get("host", ""), auth.cfg.public_url
    if auth.cfg.is_local and opened.lower() != urlsplit(public).netloc:
        log.warning(
            "the application is open at %s, but %s will send the browser back to PUBLIC_URL=%s",
            opened,
            provider,
            public,
        )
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
    known = cookies.read(request, OAUTH)
    user, path = auth.finish_oauth(provider, known, state, code, error)
    tokens = None
    if user is not None:
        agent = request.headers.get("user-agent")
        try:
            tokens = auth.sign_in(user, visit, agent, client_ip(request))
        except AuthError:  # the password was replaced at the same moment
            path = with_error(path, "sign_in_expired")
    response = RedirectResponse(
        f"{auth.cfg.public_url}{path}",
        status_code=302,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )
    cookies.forget_oauth(response)
    if tokens is not None:
        cookies.keep(request, response, tokens)
    return response
