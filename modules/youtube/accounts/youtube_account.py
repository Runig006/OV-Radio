import asyncio
import hashlib
import http.cookiejar
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from ytmusicapi.helpers import get_authorization, initialize_headers

from ov_radio.database.base import utc_now
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.errors.account_rejected_error import AccountRejectedError

# The part of the sha256 of the values that names their file, and how long a file nobody writes is kept
DIGEST_CHARS = 16
OLD_FILE_SECONDS = 24 * 3600

NETSCAPE_HEADER = "# Netscape HTTP Cookie File"
HTTP_ONLY_PREFIX = "#HttpOnly_"

# The cookies of these domains and their subdomains are the only ones kept
COOKIE_DOMAINS = ("youtube.com", "google.com")

# A signed-in session of Google has at least one of these
SIGNED_IN_COOKIES = ("SID", "__Secure-1PSID", "__Secure-3PSID")

# The page that says whether the session is signed in, and the text it says it with
CHECK_URL = "https://www.youtube.com/"
SIGNED_IN_TEXT = '"LOGGED_IN":true'
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"
TIMEOUT_SECONDS = 30

# What a browser sends to YouTube Music: the host and the path of its requests, the cookie that signs them and the user of
# the browser's list of accounts that is asked for
MUSIC_HOST = "music.youtube.com"
MUSIC_PATH = "/youtubei/v1/"
SAPISID_COOKIE = "__Secure-3PAPISID"
AUTH_USER = "0"

# Where Google rotates the cookies of a session, for each domain whose session cookie the text has: the endpoint and
# the origin a browser sends it with. A cookies.txt exported from one site has the cookies of that site only
SESSION_COOKIE = "__Secure-1PSID"
ROTATE_ENDPOINTS = {
    "google.com": ("https://accounts.google.com/RotateCookies", "https://accounts.google.com"),
    "youtube.com": ("https://accounts.youtube.com/RotateCookies", "https://accounts.youtube.com"),
}
ROTATE_BODY = '[000,"-0000000000000000000"]'

# The session is rotated as often as Google asks a browser to ("identity.hfcr", 600 seconds in its answer)
RENEW_MINUTES = 10

SIGNED_OUT_TEXT = "YouTube says the session is signed out: connect the account again"

# Two calls never write the file at once, whatever account object they got
files_lock = threading.Lock()


class YoutubeAccount(ExternalAccount):
    # A YouTube session: the text of a Netscape cookies.txt exported from a browser signed in to YouTube. yt-dlp reads it
    # from a file of the folder of the account and writes there the cookies YouTube rotates, so the file may be newer than
    # the saved values. The cookies are never logged and never in an error text
    NAME = "youtube"
    SCOPES = (AccountScope.SERVER, AccountScope.USER)

    @classmethod
    def list_fields(cls) -> list[dict[str, Any]]:
        cookies_field = {
            "key": "cookies",
            "type": "secret",
            "multiline": True,
            "default": None,
            "required": True,
        }
        return [cookies_field]

    def build_http_client(self) -> httpx.AsyncClient:
        # The tests give another one, with a transport that answers without the internet
        return httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True, headers={"User-Agent": USER_AGENT})

    async def connect(self, values: dict[str, Any]) -> None:
        text = values.get("cookies")
        if not isinstance(text, str) or text.strip() == "":
            raise AccountRejectedError("The cookies are empty: paste the content of a Netscape cookies.txt")
        cookies = self.read_cookies(text)
        if not cookies:
            raise AccountRejectedError("The cookies have none of youtube.com or google.com")
        has_session = False
        for cookie in cookies:
            if cookie.name in SIGNED_IN_COOKIES:
                has_session = True
        if not has_session:
            raise AccountRejectedError("The cookies have no signed-in session of Google: export them from a browser signed in to YouTube")

        async with self.build_http_client() as client:
            for cookie in cookies:
                client.cookies.jar.set_cookie(cookie)
            try:
                is_signed_in = await self.request_is_signed_in(client)
            except httpx.HTTPError as error:
                raise AccountRejectedError(f"YouTube could not be asked: {type(error).__name__}") from error
        if not is_signed_in:
            raise AccountRejectedError("YouTube does not take those cookies as a signed-in session")
        self.values = {
            "cookies": self.write_cookies(cookies),
        }

    async def renew(self) -> None:
        # The newest cookies, rotated by Google as it rotates the ones of a browser, then YouTube asked with them; every
        # cookie the answers set is kept. A failure to ask is raised as it is: a temporary one. A session that is signed
        # out is dead
        text = await asyncio.to_thread(self.read_newest_text)
        cookies = self.read_cookies(text)
        async with self.build_http_client() as client:
            for cookie in cookies:
                client.cookies.jar.set_cookie(cookie)
            for domain in self.list_session_domains(cookies):
                await self.rotate_cookies(client, domain)
            is_signed_in = await self.request_is_signed_in(client)
            kept = list(client.cookies.jar)
        if not is_signed_in:
            raise AccountExpiredError(SIGNED_OUT_TEXT)
        self.values = {
            "cookies": self.write_cookies(self.keep_wanted_cookies(kept)),
        }

    def list_session_domains(self, cookies: list[http.cookiejar.Cookie]) -> list[str]:
        # The domains of ROTATE_ENDPOINTS whose session cookie the text has, in the order of ROTATE_ENDPOINTS
        names = set()
        for cookie in cookies:
            if cookie.name == SESSION_COOKIE:
                names.add(cookie.domain.lstrip(".").lower())
        domains = []
        for domain in ROTATE_ENDPOINTS:
            if domain in names:
                domains.append(domain)
        return domains

    async def rotate_cookies(self, client: httpx.AsyncClient, domain: str) -> None:
        # Google answers with the new cookies of the session, which the client keeps, or with 401 when it is signed out
        url, origin = ROTATE_ENDPOINTS[domain]
        headers = {
            "Content-Type": "application/json",
            "Origin": origin,
        }
        response = await client.post(url, content=ROTATE_BODY, headers=headers)
        if response.status_code == httpx.codes.UNAUTHORIZED:
            raise AccountExpiredError(SIGNED_OUT_TEXT)
        response.raise_for_status()

    def get_renew_at(self) -> datetime | None:
        return utc_now() + timedelta(minutes=RENEW_MINUTES)

    async def request_is_signed_in(self, client: httpx.AsyncClient) -> bool:
        response = await client.get(CHECK_URL)
        response.raise_for_status()
        return SIGNED_IN_TEXT in response.text

    # region YouTube Music

    async def build_music_headers(self) -> dict[str, str]:
        # The headers YTMusic takes as browser auth, built from the newest cookies: only the ones a browser would send to
        # music.youtube.com, the authorization signed with the SAPISID, the origin and the user of the browser. Each call
        # builds its own, so the cookies of this account are in no shared client. They are never logged or in an error
        text = await asyncio.to_thread(self.read_newest_text)
        values = []
        sapisid = None
        for cookie in self.read_cookies(text):
            if not self.is_sent_to_music(cookie):
                continue
            values.append(f"{cookie.name}={cookie.value}")
            if cookie.name == SAPISID_COOKIE:
                sapisid = cookie.value
        if sapisid is None:
            raise ValueError(f"The account has no {SAPISID_COOKIE} cookie for YouTube Music: export the cookies again")
        headers = dict(initialize_headers())
        headers["cookie"] = "; ".join(values)
        headers["authorization"] = get_authorization(sapisid + " " + headers["origin"])
        headers["x-goog-authuser"] = AUTH_USER
        return headers

    def is_sent_to_music(self, cookie: http.cookiejar.Cookie) -> bool:
        # The rules of a browser for a request to https://music.youtube.com/youtubei/v1/: the domain of the cookie, its path,
        # and it is not expired
        if cookie.is_expired():
            return False
        if cookie.domain_initial_dot:
            if MUSIC_HOST != cookie.domain.lstrip(".") and not MUSIC_HOST.endswith(cookie.domain):
                return False
        elif MUSIC_HOST != cookie.domain:
            return False
        if cookie.path == MUSIC_PATH.rstrip("/"):
            return True
        return MUSIC_PATH.startswith(cookie.path.rstrip("/") + "/")

    # endregion

    # region Cookies file

    async def get_cookies_file(self) -> Path:
        # The file for yt-dlp, in the folder of this account alone. Each version of the values has its own, named by their
        # sha256, so the cookies yt-dlp rotates in it survive and a long download that began before a renew does not write
        # its old cookies over the new ones
        return await asyncio.to_thread(self.write_cookies_file)

    def build_cookies_path(self) -> Path:
        digest = self.make_digest(self.values["cookies"])
        return self.work_dir / f"cookies-{digest[:DIGEST_CHARS]}.txt"

    def write_cookies_file(self) -> Path:
        path = self.build_cookies_path()
        text = self.values["cookies"].replace("\r\n", "\n")
        if not text.endswith("\n"):
            text = text + "\n"
        with files_lock:
            if path.is_file():
                return path

            # Written beside the final name and moved, so yt-dlp never reads half a file; private to the user outside Windows
            self.work_dir.mkdir(parents=True, exist_ok=True)
            self.remove_old_files()
            temporary_path = path.with_suffix(".tmp")
            temporary_path.write_text(text, encoding="utf-8", newline="\n")
            if os.name != "nt":
                temporary_path.chmod(0o600)
            os.replace(temporary_path, path)
        return path

    def remove_old_files(self) -> None:
        # yt-dlp writes its file on every call, so one untouched for a day belongs to no download
        for path in self.work_dir.glob("cookies-*.txt"):
            if time.time() - path.stat().st_mtime > OLD_FILE_SECONDS:
                path.unlink()

    def read_newest_text(self) -> str:
        # The file of these values, where yt-dlp may have rotated cookies since; without it, the values
        path = self.build_cookies_path()
        with files_lock:
            if path.is_file():
                return path.read_text(encoding="utf-8")
        return self.values["cookies"]

    def make_digest(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    # endregion

    # region Netscape format

    def is_wanted_domain(self, domain: str) -> bool:
        name = domain.lstrip(".").lower()
        for wanted in COOKIE_DOMAINS:
            if name == wanted or name.endswith("." + wanted):
                return True
        return False

    def keep_wanted_cookies(self, cookies: list[http.cookiejar.Cookie]) -> list[http.cookiejar.Cookie]:
        kept = []
        for cookie in cookies:
            if self.is_wanted_domain(cookie.domain):
                kept.append(cookie)
        return kept

    def read_cookies(self, text: str) -> list[http.cookiejar.Cookie]:
        # The cookies of youtube.com and google.com of a Netscape cookies.txt; the ones of other sites are dropped. A line
        # that is not a cookie is a text that is not a cookies.txt
        cookies = []
        for line in text.splitlines():
            if line.strip() == "":
                continue
            is_http_only = line.startswith(HTTP_ONLY_PREFIX)
            if is_http_only:
                line = line[len(HTTP_ONLY_PREFIX):]
            elif line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) != 7:
                raise AccountRejectedError("The text is not a Netscape cookies.txt: a line has not the 7 fields of a cookie")
            domain = parts[0]
            path = parts[2]
            secure = parts[3]
            expires = parts[4]
            name = parts[5]
            value = parts[6]
            if not self.is_wanted_domain(domain):
                continue
            rest = {}
            if is_http_only:
                rest["HttpOnly"] = None
            try:
                expires_at = int(float(expires or 0))
            except (ValueError, OverflowError) as error:
                raise AccountRejectedError("The text is not a Netscape cookies.txt: the expiry of a cookie is not a number") from error

            # Without expiry, or with 0 or -1 as some exporters write it, it is a cookie of the session
            is_session = expires_at <= 0
            cookie = http.cookiejar.Cookie(
                version=0,
                name=name,
                value=value,
                port=None,
                port_specified=False,
                domain=domain,
                domain_specified=True,
                domain_initial_dot=domain.startswith("."),
                path=path,
                path_specified=True,
                secure=secure == "TRUE",
                expires=None if is_session else expires_at,
                discard=is_session,
                comment=None,
                comment_url=None,
                rest=rest,
            )
            cookies.append(cookie)
        return cookies

    def write_cookies(self, cookies: list[http.cookiejar.Cookie]) -> str:
        lines = [NETSCAPE_HEADER]
        for cookie in cookies:
            domain = cookie.domain
            if cookie.has_nonstandard_attr("HttpOnly"):
                domain = HTTP_ONLY_PREFIX + domain
            include_subdomains = "FALSE"
            if cookie.domain.startswith("."):
                include_subdomains = "TRUE"
            secure = "FALSE"
            if cookie.secure:
                secure = "TRUE"
            expires = ""
            if cookie.expires is not None:
                expires = str(cookie.expires)
            fields = [domain, include_subdomains, cookie.path, secure, expires, cookie.name, cookie.value or ""]
            lines.append("\t".join(fields))
        return "\n".join(lines) + "\n"

    # endregion
