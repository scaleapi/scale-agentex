import re
from collections.abc import Iterable
from http.cookies import CookieError, SimpleCookie
from typing import Any
from urllib.parse import unquote

import httpx

from src.adapters.authentication.exceptions import (
    AuthenticationError,
    AuthenticationGatewayError,
    AuthenticationServiceUnavailableError,
)
from src.adapters.authorization.exceptions import (
    AuthorizationError,
)
from src.domain.exceptions import ServiceError
from src.utils.cached_httpx_client import get_async_client
from src.utils.logging import make_logger

logger = make_logger(__name__)

SERVICE_ACCOUNT_AUTH_ERROR_HEADER = "X-Service-Account-Auth-Error"
SERVICE_ACCOUNT_AUTH_ERROR_VALUES = frozenset(
    {"unauthenticated", "forbidden", "unavailable"}
)
_MAX_ERROR_MESSAGE_LENGTH = 200
# Providers choose their own credential headers. Only transport and content
# negotiation headers have values that can safely be left in a diagnostic.
_NON_CREDENTIAL_HEADERS = {
    "accept",
    "accept-encoding",
    "accept-language",
    "connection",
    "content-length",
    "content-type",
    "host",
    "transfer-encoding",
    "user-agent",
}


class HttpRequestHandler:
    @staticmethod
    async def post_with_error_handling(
        base_url: str,
        path: str,
        *,
        json: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """
        Make a POST request and automatically raise appropriate exceptions based on response.

        Error handling logic:
        - X-Service-Account-Auth-Error → Service unavailable error (this
          service's own identity was rejected, not the user's credentials)
        - 3xx → Gateway error (redirects are not followed)
        - 401 → AuthenticationError
        - 403 → AuthorizationError
        - 5xx → Service unavailable error
        - Other non-200 → Service error with details
        - Network errors → ServiceUnavailableError

        Args:
            base_url: The base URL for the service
            path: The endpoint path
            json: JSON payload
            headers: Request headers

        Returns:
            The JSON response as a dictionary

        Raises:
            AuthenticationError: For 401 Unauthorized
            AuthorizationError: For 403 Forbidden
            ServiceError: For server errors or unexpected responses
        """
        client = get_async_client(base_url)

        try:
            # Auth credentials must not be forwarded to a redirect destination.
            response = await client.post(
                path, json=json, headers=headers, follow_redirects=False
            )
        except httpx.RequestError as err:
            # Transport exceptions and their chains may contain credentials.
            raise AuthenticationServiceUnavailableError(
                message="Service unreachable or timed out",
                detail=type(err).__name__,
            ) from None

        service_account_error = response.headers.get(SERVICE_ACCOUNT_AUTH_ERROR_HEADER)
        if service_account_error is not None:
            reason = service_account_error.strip().lower()
            if reason not in SERVICE_ACCOUNT_AUTH_ERROR_VALUES:
                reason = "unrecognized"
            logger.error(
                "Auth provider rejected this service's identity on %s: "
                "%s=%s (status %s)",
                path,
                SERVICE_ACCOUNT_AUTH_ERROR_HEADER,
                reason,
                response.status_code,
            )
            raise AuthenticationServiceUnavailableError(
                message=f"Auth provider rejected this service's identity ({reason})",
                detail=_provider_error_message(response),
            )

        if response.status_code == 200:
            try:
                return response.json()
            except (ValueError, RecursionError) as err:
                raise ServiceError(
                    message="Failed to parse response",
                    detail=type(err).__name__,
                ) from None

        if 300 <= response.status_code < 400:
            raise AuthenticationGatewayError(
                message=(
                    f"Auth provider returned redirect status {response.status_code} "
                    f"for {path}; redirects are not followed, so configure the "
                    "provider URL with its final origin"
                ),
            )

        error_message = _provider_error_message(response)
        if response.status_code == 401:
            raise AuthenticationError(
                message=error_message or "Unauthorized – missing or invalid credentials"
            )

        if response.status_code == 403:
            raise AuthorizationError(
                message=error_message or "Forbidden – principal lacks permission"
            )

        if response.status_code >= 500:
            raise AuthenticationServiceUnavailableError(
                message=f"Auth provider error (status {response.status_code})",
                detail=error_message,
            )

        raise ServiceError(
            message=f"Unexpected response status {response.status_code}",
            code=response.status_code,
            detail=error_message,
        )


def _provider_error_message(response: httpx.Response) -> str | None:
    # A marked success response may contain the principal. Its body is never a
    # diagnostic. Opaque JSON and HTML can also carry sensitive provider state.
    if response.status_code < 400:
        return None
    try:
        data = response.json()
    except (ValueError, RecursionError):
        media_type = response.headers.get("content-type", "").partition(";")[0].strip()
        if response.status_code < 500 or media_type.lower() != "text/plain":
            return None
        message = response.text
    else:
        if not isinstance(data, dict):
            return None
        for field in ("message", "error", "detail", "description"):
            message = data.get(field)
            if isinstance(message, str) and message:
                break
        else:
            return None

    # Include headers added by the shared HTTP client, such as cookies. Redact
    # before truncating so the cut cannot expose a partial credential.
    return _redact(message, _credential_values(response.request.headers))[
        :_MAX_ERROR_MESSAGE_LENGTH
    ]


def _credential_values(headers: httpx.Headers) -> Iterable[str]:
    for name, value in headers.multi_items():
        if name in _NON_CREDENTIAL_HEADERS:
            continue
        yield value
        if name == "cookie":
            # Providers can report a parsed cookie value without its wire quotes,
            # escapes, or percent encoding.
            cookies = SimpleCookie()
            try:
                cookies.load(value)
            except CookieError:
                continue
            for cookie in cookies.values():
                yield cookie.value
                yield unquote(cookie.value)


def _redact(text: str, secrets: Iterable[str]) -> str:
    """Remove outbound header values (credentials) a provider may echo back."""
    if not text:
        return text
    candidates = set()
    for value in secrets:
        candidates.add(value)
        for part in re.split(r"[\s;,]+", value):
            candidates.add(part)
            _, sep, rest = part.partition("=")
            if sep and rest.strip("="):
                candidates.add(rest)
            elif rest:
                # Trailing base64 padding; providers may echo it stripped.
                candidates.add(part.rstrip("="))
    candidates.discard("")
    if not candidates:
        return text
    # One pass, longest first, so a replacement is never rescanned.
    pattern = "|".join(
        re.escape(candidate) for candidate in sorted(candidates, key=len, reverse=True)
    )
    return re.sub(pattern, "[REDACTED]", text)
