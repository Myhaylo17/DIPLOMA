"""Who a request comes from: cookies, the check of the origin, and the two dependencies (ADR-0028).

A middleware reads the cookies once per request and sets renewed ones on whatever answer comes out,
also on an error. A request without our cookies costs nothing and touches no database.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Final
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Request, Response
from starlette.concurrency import run_in_threadpool

from kpitree.api.errors import ApiError, error_response
from kpitree.auth.service import OAUTH_LIFE, SESSION_LIFE, AuthService, Tokens, Visit
from kpitree.auth.store import User

ACCESS: Final = "kpitree_access"
REFRESH: Final = "kpitree_refresh"
OAUTH: Final = "kpitree_oauth"
OAUTH_PATH: Final = "/api/v1/auth/oauth"
UPLOAD_PATH: Final = "/api/v1/ingest/upload"
MAX_BODY: Final = 1024 * 1024
_SAFE = frozenset({"GET", "HEAD", "OPTIONS"})


@dataclass(frozen=True)
class CookieJar:
    """Sets the cookies: never readable by scripts, not sent with requests of other sites."""

    secure: bool

    def _set(self, response: Response, name: str, value: str, seconds: float, path: str) -> None:
        response.set_cookie(
            name,
            value,
            max_age=int(seconds),
            path=path,
            secure=self.secure,
            httponly=True,
            samesite="lax",
        )

    def _drop(self, response: Response, name: str, path: str) -> None:
        response.delete_cookie(name, path=path, secure=self.secure, httponly=True, samesite="lax")

    def keep(self, response: Response, tokens: Tokens) -> None:
        """Store new tokens. Both live as long as the session: the server sees by itself that an
        access token is over, and renews it."""
        life = SESSION_LIFE.total_seconds()
        self._set(response, ACCESS, tokens.access, life, "/")
        if tokens.refresh is not None:
            self._set(response, REFRESH, tokens.refresh, life, "/")

    def forget(self, response: Response) -> None:
        """Remove both tokens."""
        self._drop(response, ACCESS, "/")
        self._drop(response, REFRESH, "/")

    def keep_oauth(self, response: Response, value: str) -> None:
        """Store what the callback of a provider will be compared with."""
        self._set(response, OAUTH, value, OAUTH_LIFE.total_seconds(), OAUTH_PATH)

    def forget_oauth(self, response: Response) -> None:
        """It works once."""
        self._drop(response, OAUTH, OAUTH_PATH)


def _foreign(request: Request, allowed: frozenset[str]) -> bool:
    """Whether a page of another site made the browser send this."""
    origin = request.headers.get("origin")
    if origin is None:
        return request.headers.get("sec-fetch-site") == "cross-site"
    return origin.lower() not in allowed and urlsplit(origin).netloc != request.headers.get("host")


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
        access, refresh = request.cookies.get(ACCESS), request.cookies.get(REFRESH)
        if not access and not refresh:
            request.state.visit = Visit()
            return await call_next(request)
        visit = await run_in_threadpool(service.visit, access, refresh)
        request.state.visit = visit
        response = await call_next(request)
        # What a person sees may not be kept by a cache on the way.
        response.headers["Cache-Control"] = "private, no-store"
        if getattr(request.state, "cookies_set", False):
            return response  # signing in or out has written its own
        if visit.tokens is not None:
            jar.keep(response, visit.tokens)
        elif visit.stale:
            jar.forget(response)
        return response


def get_auth(request: Request) -> AuthService:
    """The sign-in of the application."""
    service: AuthService = request.app.state.auth
    return service


def get_cookies(request: Request) -> CookieJar:
    """The cookies of the application, for a route that signs in or out."""
    jar: CookieJar = request.app.state.cookies
    request.state.cookies_set = True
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
    proxies it believes)."""
    return request.client.host if request.client else "unknown"


Auth = Annotated[AuthService, Depends(get_auth)]
Cookies = Annotated[CookieJar, Depends(get_cookies)]
VisitDep = Annotated[Visit, Depends(get_visit)]
Visitor = Annotated[User | None, Depends(get_visitor)]
SignedIn = Annotated[User, Depends(get_user)]
