"""Who a request comes from: cookies, the check of the origin, and the two dependencies (ADR-0028).

A middleware reads the cookies once per request and sets renewed ones on whatever answer comes out,
also on an error. A request without our cookies costs nothing and touches no database.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from ipaddress import IPv6Address, IPv6Network, ip_address
from typing import Annotated, Final
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from kpitree.api.errors import ApiError, error_response
from kpitree.auth.service import (
    CODE_LIFE,
    DEVICE_LIFE,
    OAUTH_LIFE,
    SESSION_LIFE,
    AuthService,
    Tokens,
    Visit,
)
from kpitree.auth.store import Purpose, User

ACCESS: Final = "kpitree_access"
REFRESH: Final = "kpitree_refresh"
# Which code this browser has asked for: a cookie per purpose.
CODE_COOKIES: Final[dict[Purpose, str]] = {
    "otp_login": "kpitree_otp",
    "register_verify": "kpitree_register",
    "password_reset": "kpitree_reset",
}
DEVICE: Final = "kpitree_device"
OAUTH: Final = "kpitree_oauth"
OAUTH_PATH: Final = "/api/v1/auth/oauth"
UPLOAD_PATH: Final = "/api/v1/ingest/upload"
# Of a JSON body. The largest one the application sends has a few kilobytes. Every invalid value in
# a body becomes an error of its own, so a large one would cost much more than it weighs.
MAX_BODY: Final = 64 * 1024
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})
_LOCAL = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True)
class CookieJar:
    """Sets the cookies: never readable by scripts, not sent with requests of other sites."""

    secure: bool

    def name(self, plain: str) -> str:
        """The name of a cookie. With the prefix a browser takes it from this host only, not from a
        neighbour under the same domain, who could plant the code or the state of a sign-in of his
        own. The prefix wants the path ``/``."""
        return f"__Host-{plain}" if self.secure else plain

    def _set(self, response: Response, plain: str, value: str, seconds: float) -> None:
        response.set_cookie(
            self.name(plain),
            value,
            max_age=int(seconds),
            path="/",
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def _drop(self, response: Response, plain: str) -> None:
        response.delete_cookie(
            self.name(plain), path="/", secure=self.secure, httponly=True, samesite="lax"
        )

    def keep(self, request: Request, response: Response, tokens: Tokens) -> None:
        """Store new tokens. Both live as long as the session: the server sees by itself that an
        access token is over, and renews it."""
        life = SESSION_LIFE.total_seconds()
        self._set(response, ACCESS, tokens.access, life)
        if tokens.refresh is not None:
            self._set(response, REFRESH, tokens.refresh, life)
        request.state.cookies_set = True

    def forget(self, request: Request, response: Response) -> None:
        """Remove both tokens."""
        self._drop(response, ACCESS)
        self._drop(response, REFRESH)
        request.state.cookies_set = True

    def keep_code(self, response: Response, purpose: Purpose, value: str) -> None:
        """Store which code this browser has asked for."""
        self._set(response, CODE_COOKIES[purpose], value, CODE_LIFE.total_seconds())

    def forget_code(self, response: Response, purpose: Purpose) -> None:
        """The code is used."""
        self._drop(response, CODE_COOKIES[purpose])

    def keep_device(self, response: Response, value: str) -> None:
        """Store that the owner of an address has signed in here; it outlives the session."""
        self._set(response, DEVICE, value, DEVICE_LIFE.total_seconds())

    def keep_oauth(self, response: Response, value: str) -> None:
        """Store what the callback of a provider will be compared with."""
        self._set(response, OAUTH, value, OAUTH_LIFE.total_seconds())

    def forget_oauth(self, response: Response) -> None:
        """It works once."""
        self._drop(response, OAUTH)

    def read(self, request: Request, plain: str) -> str | None:
        """What this browser holds under the name."""
        return request.cookies.get(self.name(plain))


def _foreign(request: Request, allowed: frozenset[str]) -> bool:
    """Whether a page of another site made the browser send this."""
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site") == "cross-site"
    if origin.lower() in allowed:
        return False
    # On this machine also under another name or port. A host name alone proves nothing: a site can
    # let its own name point here.
    try:
        parts = urlsplit(origin)
    except ValueError:
        return True
    return parts.hostname not in _LOCAL or parts.netloc != request.headers.get("host")


def _too_much(request: Request) -> ApiError | None:
    """A body that a route would read into memory has to say its size, and it has to be small.
    The upload of a file checks its own body."""
    if request.method in _SAFE or request.url.path == UPLOAD_PATH:
        return None
    length = request.headers.get("content-length")
    if length is None and "transfer-encoding" in request.headers:
        problem = ApiError(411, "length_required", "The request does not say how long it is.")
    elif length is not None and (not length.isdigit() or int(length[:20]) > MAX_BODY):
        problem = ApiError(413, "request_too_large", "The request is too large.")
    else:
        return None
    problem.unread_body = True
    return problem


def install_visitors(app: FastAPI, service: AuthService, origins: list[str]) -> None:
    """Add the middleware. It must be added before the one that names the trace id."""
    allowed = frozenset([service.cfg.public_url, *(o.lower() for o in origins)])
    jar = CookieJar(service.cfg.auth_cookie_secure)
    app.state.auth = service
    app.state.cookies = jar
    logging.getLogger("uvicorn.access").addFilter(_hide_answers)

    @app.middleware("http")
    async def visitor(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # SameSite=Lax already keeps the cookies away from such a request; this is the second lock,
        # and the only one for signing in, which needs no cookie.
        if request.method not in _SAFE and _foreign(request, allowed):
            refused = ApiError(403, "cross_site_request", "This request came from another site.")
            refused.unread_body = True
            return error_response(request, refused)
        if (problem := _too_much(request)) is not None:
            return error_response(request, problem)
        access = jar.read(request, ACCESS)
        refresh = jar.read(request, REFRESH)
        if not access and not refresh:
            request.state.visit = Visit()
            return await call_next(request)
        # The answer to an upload may come much later than those to requests sent after it. New
        # tokens in it would replace newer ones.
        renew = request.url.path != UPLOAD_PATH
        visit = await run_in_threadpool(service.visit, access, refresh, renew)
        request.state.visit = visit
        response = await call_next(request)
        # What a person sees may not be kept by a cache on the way.
        response.headers["Cache-Control"] = "private, no-store"
        if getattr(request.state, "cookies_set", False):
            return response  # signing in or out has written its own
        if visit.tokens is not None:
            jar.keep(request, response, visit.tokens)
        elif visit.stale:
            jar.forget(request, response)
        return response


def get_auth(request: Request) -> AuthService:
    """The sign-in of the application."""
    service: AuthService = request.app.state.auth
    return service


def get_cookies(request: Request) -> CookieJar:
    """The cookies of the application, for a route that signs in or out."""
    jar: CookieJar = request.app.state.cookies
    return jar


def get_visit(request: Request) -> Visit:
    """The session of the request; an empty one for a guest."""
    visit: Visit = request.state.visit
    return visit


def get_visitor(visit: Annotated[Visit, Depends(get_visit)]) -> User | None:
    """The user who is signed in, or ``None`` for a guest."""
    return visit.user


def get_user(visitor: Annotated[User | None, Depends(get_visitor)]) -> User:
    """The user who is signed in.

    Raises:
        ApiError: 401 ``sign_in_required`` for a guest.
    """
    if visitor is None:
        raise ApiError(401, "sign_in_required", "Sign in to work with your own data sets.")
    return visitor


def client_ip(request: Request) -> str:
    """The network address of the client, as uvicorn sees it (``FORWARDED_ALLOW_IPS`` names the
    proxies it believes). Of IPv6 the first 64 bits: one connection has all addresses of its /64."""
    text = request.client.host if request.client else "unknown"
    try:
        address = ip_address(text.partition("%")[0])
    except ValueError:
        return text
    if isinstance(address, IPv6Address):
        if address.ipv4_mapped is None:
            return str(IPv6Network((address, 64), strict=False))
        address = address.ipv4_mapped
    return str(address)


def _hide_answers(record: logging.LogRecord) -> bool:
    """The access log of uvicorn names each address with its query. The one a provider sends the
    browser back to holds a code."""
    if isinstance(record.args, tuple):
        record.args = tuple(
            a.partition("?")[0] if isinstance(a, str) and a.startswith(OAUTH_PATH) else a
            for a in record.args
        )
    return True


Auth = Annotated[AuthService, Depends(get_auth)]
Cookies = Annotated[CookieJar, Depends(get_cookies)]
VisitDep = Annotated[Visit, Depends(get_visit)]
Visitor = Annotated[User | None, Depends(get_visitor)]
SignedIn = Annotated[User, Depends(get_user)]
