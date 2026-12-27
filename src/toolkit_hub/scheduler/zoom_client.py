from __future__ import annotations

import base64
import json
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Callable

from .repositories import TokenRepository
from .timezone import resolve_local_datetime_info


# [1] Adapter / Gateway Pattern: isolate Zoom Server-to-Server OAuth v2 HTTP calls and token caching
class ZoomOAuthClient:
    """External gateway communicating with Zoom OAuth and Meeting creation APIs.

    Caches bearer tokens in SQLite via TokenRepository and automatically refreshes
    once when Zoom responds with HTTP 401.
    """

    def __init__(
        self,
        token_repo: TokenRepository,
        http_opener: Callable[..., object] = urllib.request.urlopen,
    ) -> None:
        """Wire token persistence and injectable HTTP opener.

        @param token_repo TokenRepository storing Zoom credentials and cached bearer token.
        @param http_opener Callable matching urllib.request.urlopen (injectable for tests).
        """
        self._tokens = token_repo
        self._urlopen = http_opener

    # [2] Gateway Pattern: fetch and persist a fresh Server-to-Server OAuth bearer token
    def _fetch_and_cache_token(
        self,
        account_id: str,
        client_id: str,
        client_secret: str,
    ) -> tuple[str | None, dict | None]:
        """Request a new Zoom access_token and cache its UTC expiry in SQLite."""
        token_url = (
            "https://zoom.us/oauth/token?grant_type=account_credentials"
            f"&account_id={urllib.parse.quote(account_id)}"
        )
        basic_creds = base64.b64encode(f"{client_id}:{client_secret}".encode("utf-8")).decode("ascii")
        req = urllib.request.Request(
            token_url,
            data=b"",
            headers={"Authorization": f"Basic {basic_creds}"},
            method="POST",
        )
        try:
            with self._urlopen(req, timeout=12) as resp:  # type: ignore[union-attr]
                token_data = json.loads(resp.read().decode("utf-8"))
                new_tok = token_data.get("access_token")
                expires_in = int(token_data.get("expires_in", 3500) or 3500)
                if new_tok:
                    expires_iso = (
                        datetime.now(timezone.utc) + timedelta(seconds=expires_in)
                    ).strftime("%Y-%m-%dT%H:%M:%SZ")
                    self._tokens.upsert_token(
                        token_key="ZOOM_ACCESS_TOKEN",
                        token_value=new_tok,
                        service_name="zoom",
                        is_secret=True,
                        expires_at=expires_iso,
                    )
                    return new_tok, None
                return None, {"error": "Zoom OAuth response did not include an access_token"}
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            self._tokens.delete_token("ZOOM_ACCESS_TOKEN")
            return None, {
                "error": (
                    f"Zoom OAuth HTTP {exc.code} ({err_body}). "
                    "If your Zoom tokens were reset, delete or update them in SQLite."
                ),
                "prompt_setup": exc.code in (400, 401, 403),
                "service": "zoom",
            }
        except Exception as exc:
            return None, {"error": f"Zoom OAuth connection error {exc}"}

    def _resolve_valid_token(
        self,
        account_id: str,
        client_id: str,
        client_secret: str,
    ) -> tuple[str | None, dict | None]:
        """Return a non-expired cached Zoom bearer token or negotiate a fresh one."""
        cached = self._tokens.get_token("ZOOM_ACCESS_TOKEN", mask_secrets=False)
        if cached and cached.get("token_value") and cached.get("expires_at"):
            try:
                exp_dt = datetime.strptime(cached["expires_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc
                )
                if exp_dt > datetime.now(timezone.utc) + timedelta(seconds=60):
                    return cached["token_value"], None
            except Exception:
                pass
        return self._fetch_and_cache_token(account_id, client_id, client_secret)

    # [3] Gateway Pattern: schedule localized Zoom meeting with single 401 token-refresh retry
    def create_meeting(
        self,
        *,
        topic: str,
        start_time_local: str,
        timezone_name: str,
        duration_min: int,
    ) -> dict:
        """Create a scheduled Zoom meeting localized to timezone_name.

        @param topic Meeting title (e.g. 'Alex01').
        @param start_time_local Local wall-clock start time ('YYYY-MM-DDTHH:MM').
        @param timezone_name IANA timezone identifier.
        @param duration_min Session duration in minutes.
        @returns Dict with zoom_meeting_id and zoom_join_url, or error metadata.
        """
        env = self._tokens.get_effective_env_map()
        account_id = env.get("ZOOM_ACCOUNT_ID", "").strip()
        client_id = env.get("ZOOM_CLIENT_ID", "").strip()
        client_secret = env.get("ZOOM_CLIENT_SECRET", "").strip()

        missing = [
            k
            for k, v in (
                ("ZOOM_ACCOUNT_ID", account_id),
                ("ZOOM_CLIENT_ID", client_id),
                ("ZOOM_CLIENT_SECRET", client_secret),
            )
            if not v
        ]
        if missing:
            return {
                "error": f"Required Zoom credentials not yet configured in SQLite ({', '.join(missing)})",
                "prompt_setup": True,
                "service": "zoom",
                "missing_tokens": missing,
            }

        t_info = resolve_local_datetime_info(start_time_local, timezone_name, duration_min)
        access_token, err_dict = self._resolve_valid_token(account_id, client_id, client_secret)
        if err_dict or not access_token:
            return err_dict or {"error": "Zoom OAuth token unavailable"}

        payload = json.dumps(
            {
                "topic": topic,
                "type": 2,
                "start_time": f"{t_info['start_time_local']}:00",
                "duration": int(duration_min or 60),
                "timezone": t_info["timezone"],
                "agenda": f"Scheduled Session ({t_info['display_local']})",
            }
        ).encode("utf-8")

        for attempt in range(2):
            req = urllib.request.Request(
                "https://api.zoom.us/v2/users/me/meetings",
                data=payload,
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            try:
                with self._urlopen(req, timeout=12) as resp:  # type: ignore[union-attr]
                    meet_data = json.loads(resp.read().decode("utf-8"))
                    return {
                        "zoom_meeting_id": str(meet_data.get("id", "")),
                        "zoom_join_url": meet_data.get("join_url", ""),
                    }
            except urllib.error.HTTPError as exc:
                err_body = exc.read().decode("utf-8", errors="replace")
                if exc.code == 401 and attempt == 0:
                    self._tokens.delete_token("ZOOM_ACCESS_TOKEN")
                    access_token, err_dict = self._fetch_and_cache_token(
                        account_id, client_id, client_secret
                    )
                    if err_dict or not access_token:
                        return err_dict or {"error": "Zoom OAuth refresh failed"}
                    continue
                return {
                    "error": f"Zoom API HTTP {exc.code} {err_body}",
                    "prompt_setup": exc.code in (401, 403),
                    "service": "zoom",
                }
            except Exception as exc:
                return {"error": f"Zoom API request error {exc}"}

        return {"error": "Zoom meeting creation failed after token refresh"}
