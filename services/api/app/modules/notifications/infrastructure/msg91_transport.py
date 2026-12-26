"""MSG91 v5 HTTP adapter and credential-free local/test OtpTransport implementation."""

from __future__ import annotations

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import ExternalServiceUnavailableError
from app.modules.notifications.domain.otp_transport import (
    OtpDispatchResult,
    OtpTransport,
    OtpTransportAmbiguousError,
    OtpTransportPreSendError,
)


class DisabledOrTestOtpTransport:
    """OtpTransport failing closed in non-dev envs or returning test acceptance locally."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    async def send_otp(
        self,
        *,
        phone_e164: str,
        otp_code: str,
        ttl_seconds: int,
        request_id: str | None = None,
    ) -> OtpDispatchResult:
        del phone_e164, otp_code, ttl_seconds
        if not self._settings.otp_delivery_enabled:
            raise ExternalServiceUnavailableError(
                "OTP SMS delivery is currently disabled by operator configuration."
            )
        if self._settings.app_env in {"staging", "production"}:
            raise ExternalServiceUnavailableError(
                "OTP delivery provider credentials are not configured for this environment."
            )
        return OtpDispatchResult(
            provider_request_id=f"local-{request_id or 'dev'}",
            accepted=True,
        )


class Msg91OtpTransport:
    """MSG91 SendOTP v5 async adapter (`connect=2s`, `read=5s`, `0` automatic retries)."""

    def __init__(
        self,
        *,
        auth_key: str,
        template_id: str,
        sender_id: str,
        base_url: str = "https://control.msg91.com/api/v5/otp",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self._auth_key = auth_key
        self._template_id = template_id
        self._sender_id = sender_id
        self._base_url = base_url
        self._http_client = http_client

    async def send_otp(
        self,
        *,
        phone_e164: str,
        otp_code: str,
        ttl_seconds: int,
        request_id: str | None = None,
    ) -> OtpDispatchResult:
        del request_id
        timeout = httpx.Timeout(connect=2.0, read=5.0, write=5.0, pool=2.0)
        params = {
            "template_id": self._template_id,
            "mobile": phone_e164.lstrip("+"),
            "otp": otp_code,
            "otp_length": str(len(otp_code)),
            "otp_expiry": str(max(1, ttl_seconds // 60)),
            "sender": self._sender_id,
        }
        headers = {
            "authkey": self._auth_key,
            "content-type": "application/json",
        }

        async def _post(client: httpx.AsyncClient) -> httpx.Response:
            return await client.post(
                self._base_url,
                params=params,
                headers=headers,
                json={},
            )

        try:
            if self._http_client is not None:
                response = await _post(self._http_client)
            else:
                transport = httpx.AsyncHTTPTransport(retries=0)
                async with httpx.AsyncClient(timeout=timeout, transport=transport) as client:
                    response = await _post(client)
        except (httpx.ConnectTimeout, httpx.ConnectError) as exc:
            raise OtpTransportPreSendError(f"pre_send_connect:{type(exc).__name__}") from exc
        except (
            httpx.ReadTimeout,
            httpx.WriteTimeout,
            httpx.RemoteProtocolError,
            httpx.ReadError,
        ) as exc:
            raise OtpTransportAmbiguousError(f"ambiguous_timeout:{type(exc).__name__}") from exc
        except httpx.TimeoutException as exc:
            raise OtpTransportAmbiguousError(f"ambiguous_timeout:{type(exc).__name__}") from exc
        except httpx.HTTPError as exc:
            raise OtpTransportAmbiguousError(f"ambiguous_http:{type(exc).__name__}") from exc

        if response.status_code in {400, 401, 403, 404, 422}:
            raise OtpTransportPreSendError(f"pre_send_rejected:{response.status_code}")
        if response.status_code >= 500 or response.status_code == 429:
            raise OtpTransportAmbiguousError(f"ambiguous_status:{response.status_code}")
        if response.status_code != 200:
            raise OtpTransportAmbiguousError(f"ambiguous_status:{response.status_code}")

        try:
            payload = response.json()
        except ValueError as exc:
            raise OtpTransportAmbiguousError("ambiguous_malformed_json") from exc

        if not isinstance(payload, dict) or payload.get("type") != "success":
            raise OtpTransportAmbiguousError("ambiguous_provider_payload")

        req_id = payload.get("request_id")
        return OtpDispatchResult(
            provider_request_id=str(req_id) if req_id is not None else None,
            accepted=True,
        )


def build_otp_transport(settings: Settings | None = None) -> OtpTransport:
    """Construct active OtpTransport honoring kill switch and production fail-closed checks."""
    active_settings = settings or get_settings()
    has_creds = bool(
        active_settings.msg91_auth_key.strip()
        and active_settings.msg91_template_id.strip()
        and active_settings.msg91_sender_id.strip()
    )
    if not active_settings.otp_delivery_enabled or not has_creds:
        return DisabledOrTestOtpTransport(active_settings)
    return Msg91OtpTransport(
        auth_key=active_settings.msg91_auth_key,
        template_id=active_settings.msg91_template_id,
        sender_id=active_settings.msg91_sender_id,
        base_url=active_settings.msg91_base_url,
    )
