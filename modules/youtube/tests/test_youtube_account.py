from ov_radio.testing.test_environment import TEMP_DIR

import os
import time
import unittest
from datetime import timedelta
from pathlib import Path

import httpx
from ytmusicapi import YTMusic
from ytmusicapi.auth.types import AuthType

from ov_radio.database.base import utc_now
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.errors.account_rejected_error import AccountRejectedError

from ..accounts.youtube_account import YoutubeAccount

SIGNED_IN_PAGE = '<html><script>ytcfg.set({"LOGGED_IN":true})</script></html>'
SIGNED_OUT_PAGE = '<html><script>ytcfg.set({"LOGGED_IN":false})</script></html>'
FAR_FUTURE = "2000000000"
PAST = "1000000000"
SECRET = "very-secret-value"
SAPISID = "sapisid-secret-value"


def build_line(domain: str, name: str, value: str, is_http_only: bool = False) -> str:
    # A line of a Netscape cookies.txt
    prefix = ""
    if is_http_only:
        prefix = "#HttpOnly_"
    include_subdomains = "FALSE"
    if domain.startswith("."):
        include_subdomains = "TRUE"
    fields = [prefix + domain, include_subdomains, "/", "TRUE", FAR_FUTURE, name, value]
    return "\t".join(fields)


def build_cookies(lines: list[str]) -> str:
    return "# Netscape HTTP Cookie File\n" + "\n".join(lines) + "\n"


SIGNED_IN_COOKIES = build_cookies([
    build_line(".youtube.com", "SID", SECRET),
    build_line(".google.com", "__Secure-3PSID", SECRET + "-google", True),
    build_line("accounts.google.com", "ACCOUNT_CHOOSER", "chooser"),
    build_line(".example.com", "tracker", "elsewhere"),
    build_line(".notyoutube.com", "tracker", "lookalike"),
])


def build_music_line(domain: str, name: str, value: str, path: str = "/", expires: str = FAR_FUTURE) -> str:
    # A line of a Netscape cookies.txt with the path and the expiry of the cookie
    include_subdomains = "FALSE"
    if domain.startswith("."):
        include_subdomains = "TRUE"
    fields = [domain, include_subdomains, path, "TRUE", expires, name, value]
    return "\t".join(fields)


# What a browser sends to music.youtube.com is the first four; the others are not for it
BROWSER_COOKIES = build_cookies([
    build_music_line(".youtube.com", "SID", SECRET),
    build_music_line(".youtube.com", "__Secure-3PAPISID", SAPISID),
    build_music_line("music.youtube.com", "VISITOR", "music-only"),
    build_music_line(".youtube.com", "SAME_PATH", "here", path="/youtubei"),
    build_music_line("youtube.com", "HOST_ONLY", "not-for-subdomains"),
    build_music_line("www.youtube.com", "OTHER_HOST", "another-host"),
    build_music_line(".google.com", "__Secure-3PSID", "google-only"),
    build_music_line(".youtube.com", "EXPIRED", "old", expires=PAST),
    build_music_line(".youtube.com", "OTHER_PATH", "elsewhere", path="/other"),
    build_music_line(".notyoutube.com", "LOOKALIKE", "lookalike"),
])


# A session with its cookie on both domains, the export of a browser signed in to Google and YouTube
SESSION_COOKIES = build_cookies([
    build_line(".youtube.com", "SID", SECRET),
    build_line(".youtube.com", "__Secure-1PSID", SECRET + "-youtube", True),
    build_line(".google.com", "__Secure-1PSID", SECRET + "-google", True),
])

GOOGLE_ROTATE_URL = "https://accounts.google.com/RotateCookies"
YOUTUBE_ROTATE_URL = "https://accounts.youtube.com/RotateCookies"


class FakeYoutubeAccount(YoutubeAccount):
    # The account with a service that answers without the internet: handler is the transport of the client
    handler = None

    def build_http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(type(self).handler), follow_redirects=True)


class TestYoutubeAccount(unittest.IsolatedAsyncioTestCase):

    async def asyncSetUp(self) -> None:
        self.requests: list[httpx.Request] = []
        self.page = SIGNED_IN_PAGE
        self.set_cookies: list[str] = []
        self.rotate_status = 200
        FakeYoutubeAccount.handler = self.answer
        self.work_dir = TEMP_DIR / "accounts" / self.id()

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        page = self.page
        # A session YouTube does not know is signed out whatever the page of the test says
        if "SID=" not in request.headers.get("cookie", ""):
            page = SIGNED_OUT_PAGE
        headers = []
        for text in self.set_cookies:
            headers.append(("set-cookie", text))
        if request.url.path == "/RotateCookies":
            return httpx.Response(self.rotate_status, text=")]}'", headers=headers)
        return httpx.Response(200, text=page, headers=headers)

    def build_account(self, values: dict[str, str] | None = None, work_dir: Path | None = None) -> FakeYoutubeAccount:
        if values is None:
            values = {}
        if work_dir is None:
            work_dir = self.work_dir
        return FakeYoutubeAccount(1, values, work_dir)

    async def connect_account(self, cookies: str = SIGNED_IN_COOKIES, work_dir: Path | None = None) -> FakeYoutubeAccount:
        account = self.build_account(None, work_dir)
        values = {
            "cookies": cookies,
        }
        await account.connect(values)
        return account

    def list_cookie_names(self, text: str) -> list[str]:
        names = []
        for line in text.splitlines():
            if not line.startswith("# Netscape") and line.strip() != "":
                names.append(line.split("\t")[5])
        return names

    def test_the_account_asks_for_the_cookies_as_a_secret_of_many_lines(self) -> None:
        field = YoutubeAccount.list_fields()[0]

        self.assertEqual(field["key"], "cookies")
        self.assertEqual(field["type"], "secret")
        self.assertTrue(field["multiline"])
        self.assertTrue(field["required"])

    async def test_connect_keeps_only_the_cookies_of_youtube_and_google(self) -> None:
        account = await self.connect_account()

        names = self.list_cookie_names(account.values["cookies"])

        self.assertEqual(names, ["SID", "__Secure-3PSID", "ACCOUNT_CHOOSER"])
        self.assertNotIn("elsewhere", account.values["cookies"])
        self.assertNotIn("lookalike", account.values["cookies"])
        # What is kept is a cookies.txt: the http only mark stays
        self.assertIn("#HttpOnly_.google.com", account.values["cookies"])

    async def test_connect_asks_youtube_with_the_cookies_once(self) -> None:
        await self.connect_account()

        self.assertEqual(len(self.requests), 1)
        self.assertEqual(str(self.requests[0].url), "https://www.youtube.com/")
        self.assertIn("SID=" + SECRET, self.requests[0].headers["cookie"])
        self.assertNotIn("elsewhere", self.requests[0].headers["cookie"])

    async def test_a_signed_in_session_connects(self) -> None:
        account = await self.connect_account()

        self.assertIn("SID", self.list_cookie_names(account.values["cookies"]))
        self.assertIsNotNone(account.get_renew_at())

    async def test_a_signed_out_session_is_rejected_without_the_cookies_in_the_text(self) -> None:
        self.page = SIGNED_OUT_PAGE

        with self.assertRaises(AccountRejectedError) as raised:
            await self.connect_account()

        self.assertIn("does not take those cookies", str(raised.exception))
        self.assertNotIn(SECRET, str(raised.exception))

    async def test_cookies_without_a_session_of_google_are_rejected_before_asking(self) -> None:
        cookies = build_cookies([build_line(".youtube.com", "VISITOR_INFO1_LIVE", "visitor")])

        with self.assertRaisesRegex(AccountRejectedError, "no signed-in session"):
            await self.connect_account(cookies)

        self.assertEqual(self.requests, [])

    async def test_cookies_of_other_sites_only_are_rejected(self) -> None:
        cookies = build_cookies([build_line(".example.com", "SID", SECRET)])

        with self.assertRaisesRegex(AccountRejectedError, "none of youtube.com or google.com"):
            await self.connect_account(cookies)

    async def test_a_text_that_is_not_a_cookies_file_is_rejected_without_being_repeated(self) -> None:
        with self.assertRaises(AccountRejectedError) as raised:
            await self.connect_account("this is " + SECRET + " not a cookies file")

        self.assertNotIn(SECRET, str(raised.exception))
        with self.assertRaisesRegex(AccountRejectedError, "empty"):
            await self.connect_account("   ")

    async def test_a_youtube_that_does_not_answer_rejects_the_connect(self) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route")

        FakeYoutubeAccount.handler = refuse

        with self.assertRaisesRegex(AccountRejectedError, "could not be asked: ConnectError"):
            await self.connect_account()

    async def test_renew_keeps_every_cookie_the_answer_sets(self) -> None:
        account = await self.connect_account()
        saved_values = account.values
        renewed = self.build_account(saved_values)
        self.set_cookies = [
            "SIDCC=rotated; Domain=.youtube.com; Path=/; Secure; HttpOnly; Expires=Wed, 01 Jan 2031 00:00:00 GMT",
            "SID=" + SECRET + "-new; Domain=.youtube.com; Path=/; Secure; Expires=Wed, 01 Jan 2031 00:00:00 GMT",
        ]

        await renewed.renew()

        text = renewed.values["cookies"]
        self.assertEqual(sorted(self.list_cookie_names(text)), ["ACCOUNT_CHOOSER", "SID", "SIDCC", "__Secure-3PSID"])
        self.assertIn("SIDCC\trotated", text)
        self.assertIn("SID\t" + SECRET + "-new", text)
        self.assertIn("#HttpOnly_.youtube.com\tTRUE\t/\tTRUE", text)

    async def test_the_renew_comes_every_ten_minutes(self) -> None:
        renew_at = self.build_account().get_renew_at()

        self.assertLess(abs(renew_at - (utc_now() + timedelta(minutes=10))), timedelta(minutes=1))

    async def test_renew_rotates_the_session_of_each_domain_before_asking_youtube(self) -> None:
        renewed = self.build_account(await self.connect_values(SESSION_COOKIES))
        self.requests = []

        await renewed.renew()

        urls = []
        for request in self.requests:
            urls.append(str(request.url))
        self.assertEqual(urls, [GOOGLE_ROTATE_URL, YOUTUBE_ROTATE_URL, "https://www.youtube.com/"])
        self.assertEqual(self.requests[0].method, "POST")
        self.assertEqual(self.requests[0].headers["origin"], "https://accounts.google.com")
        self.assertEqual(self.requests[1].headers["origin"], "https://accounts.youtube.com")
        self.assertEqual(self.requests[0].content, b'[000,"-0000000000000000000"]')
        self.assertIn("__Secure-1PSID=" + SECRET + "-google", self.requests[0].headers["cookie"])
        self.assertIn("__Secure-1PSID=" + SECRET + "-youtube", self.requests[1].headers["cookie"])

    async def test_a_cookies_file_of_youtube_alone_rotates_only_youtube(self) -> None:
        cookies = build_cookies([
            build_line(".youtube.com", "SID", SECRET),
            build_line(".youtube.com", "__Secure-1PSID", SECRET + "-youtube", True),
        ])
        renewed = self.build_account(await self.connect_values(cookies))
        self.requests = []

        await renewed.renew()

        self.assertEqual(str(self.requests[0].url), YOUTUBE_ROTATE_URL)
        self.assertEqual(len(self.requests), 2)

    async def test_the_cookies_google_rotates_are_kept(self) -> None:
        renewed = self.build_account(await self.connect_values(SESSION_COOKIES))
        self.set_cookies = [
            "__Secure-1PSIDTS=rotated; Domain=.google.com; Path=/; Secure; Expires=Wed, 01 Jan 2031 00:00:00 GMT",
        ]

        await renewed.renew()

        self.assertIn("__Secure-1PSIDTS\trotated", renewed.values["cookies"])

    async def test_a_rotation_google_refuses_is_a_dead_session(self) -> None:
        renewed = self.build_account(await self.connect_values(SESSION_COOKIES))
        self.rotate_status = 401

        with self.assertRaises(AccountExpiredError) as raised:
            await renewed.renew()

        self.assertIn("signed out", str(raised.exception))
        self.assertNotIn(SECRET, str(raised.exception))

    async def test_a_rotation_that_fails_otherwise_is_a_temporary_failure(self) -> None:
        renewed = self.build_account(await self.connect_values(SESSION_COOKIES))
        self.rotate_status = 500

        with self.assertRaises(httpx.HTTPStatusError):
            await renewed.renew()

    async def test_a_session_that_is_signed_out_is_dead(self) -> None:
        account = await self.connect_account()
        renewed = self.build_account(account.values)
        self.page = SIGNED_OUT_PAGE

        with self.assertRaises(AccountExpiredError) as raised:
            await renewed.renew()

        self.assertNotIn(SECRET, str(raised.exception))

    async def test_a_youtube_that_does_not_answer_is_a_temporary_failure_of_the_renew(self) -> None:
        account = await self.connect_account()
        renewed = self.build_account(account.values)

        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("no route")

        FakeYoutubeAccount.handler = refuse

        with self.assertRaises(httpx.ConnectError):
            await renewed.renew()

    async def test_the_cookies_file_is_written_in_the_folder_of_the_account(self) -> None:
        account = self.build_account(await self.connect_values())

        path = await account.get_cookies_file()

        self.assertEqual(path.parent, self.work_dir)
        self.assertEqual(path.read_text(encoding="utf-8"), account.values["cookies"])

    async def test_the_cookies_yt_dlp_rotates_in_the_file_survive_the_next_call(self) -> None:
        account = self.build_account(await self.connect_values())
        path = await account.get_cookies_file()
        rotated = path.read_text(encoding="utf-8") + build_line(".youtube.com", "SIDCC", "rotated-by-ytdlp") + "\n"
        path.write_text(rotated, encoding="utf-8")

        again = await self.build_account(account.values).get_cookies_file()

        self.assertEqual(again.read_text(encoding="utf-8"), rotated)

    async def test_a_download_older_than_a_renew_keeps_its_own_file(self) -> None:
        old = self.build_account(await self.connect_values())
        await old.get_cookies_file()
        new_values = {
            "cookies": build_cookies([build_line(".youtube.com", "SID", "renewed-session")]),
        }
        new_path = await self.build_account(new_values).get_cookies_file()
        rotated = new_path.read_text(encoding="utf-8") + build_line(".youtube.com", "SIDCC", "rotated-later") + "\n"
        new_path.write_text(rotated, encoding="utf-8")

        old_path = await old.get_cookies_file()

        self.assertNotEqual(old_path, new_path)
        self.assertEqual(new_path.read_text(encoding="utf-8"), rotated)

    async def test_the_file_nobody_writes_for_a_day_goes_away(self) -> None:
        old_path = await self.build_account(await self.connect_values()).get_cookies_file()
        two_days_ago = time.time() - 2 * 24 * 3600
        os.utime(old_path, (two_days_ago, two_days_ago))
        new_values = {
            "cookies": build_cookies([build_line(".youtube.com", "SID", "renewed-session")]),
        }

        new_path = await self.build_account(new_values).get_cookies_file()

        self.assertFalse(old_path.exists())
        self.assertTrue(new_path.exists())

    def test_the_expiry_is_read_as_the_exporters_write_it(self) -> None:
        account = self.build_account({})
        for expires, expected in (("1900000000.52", 1900000000), ("-1", None), ("0", None), ("", None)):
            fields = [".youtube.com", "TRUE", "/", "TRUE", expires, "SID", "x"]
            self.assertEqual(account.read_cookies("\t".join(fields))[0].expires, expected)
        with self.assertRaises(AccountRejectedError):
            account.read_cookies("\t".join([".youtube.com", "TRUE", "/", "TRUE", "tomorrow", "SID", "x"]))

    async def test_new_values_replace_the_file(self) -> None:
        account = self.build_account(await self.connect_values())
        path = await account.get_cookies_file()
        path.write_text("rotated\n", encoding="utf-8")
        other = build_cookies([build_line(".youtube.com", "SID", "another-session")])

        other_values = {
            "cookies": other,
        }
        replaced = await self.build_account(other_values).get_cookies_file()

        self.assertEqual(replaced.read_text(encoding="utf-8"), other)

    async def test_a_renew_takes_the_cookies_yt_dlp_rotated_and_saves_them(self) -> None:
        account = self.build_account(await self.connect_values())
        path = await account.get_cookies_file()
        rotated = path.read_text(encoding="utf-8") + build_line(".youtube.com", "SIDCC", "rotated-by-ytdlp") + "\n"
        path.write_text(rotated, encoding="utf-8")

        await self.build_account(account.values).renew()
        renewed = self.build_account(account.values)
        await renewed.renew()

        self.assertIn("rotated-by-ytdlp", self.requests[-1].headers["cookie"])
        self.assertIn("SIDCC\trotated-by-ytdlp", renewed.values["cookies"])

    async def test_a_renew_after_new_values_does_not_take_the_old_file(self) -> None:
        account = self.build_account(await self.connect_values())
        path = await account.get_cookies_file()
        path.write_text(build_cookies([build_line(".youtube.com", "SID", "old-file")]), encoding="utf-8")
        other = build_cookies([build_line(".youtube.com", "SID", "fresh-values")])

        other_values = {
            "cookies": other,
        }
        await self.build_account(other_values).renew()

        self.assertIn("SID=fresh-values", self.requests[-1].headers["cookie"])

    async def test_every_account_has_a_file_of_its_own(self) -> None:
        first_dir = self.work_dir / "first"
        second_dir = self.work_dir / "second"
        first = self.build_account(await self.connect_values(), first_dir)
        other_values = {
            "cookies": build_cookies([build_line(".youtube.com", "SID", "the-second")]),
        }
        second = self.build_account(other_values, second_dir)

        first_path = await first.get_cookies_file()
        second_path = await second.get_cookies_file()

        self.assertNotEqual(first_path, second_path)
        self.assertIn(SECRET, first_path.read_text(encoding="utf-8"))
        self.assertNotIn(SECRET, second_path.read_text(encoding="utf-8"))
        self.assertIn("the-second", second_path.read_text(encoding="utf-8"))

    async def test_the_music_headers_have_only_the_cookies_a_browser_sends_to_youtube_music(self) -> None:
        headers = await self.build_account({"cookies": BROWSER_COOKIES}).build_music_headers()

        cookies = headers["cookie"].split("; ")
        self.assertEqual(cookies, [f"SID={SECRET}", f"__Secure-3PAPISID={SAPISID}", "VISITOR=music-only", "SAME_PATH=here"])
        self.assertEqual(headers["origin"], "https://music.youtube.com")
        self.assertEqual(headers["x-goog-authuser"], "0")
        self.assertRegex(headers["authorization"], r"^SAPISIDHASH \d+_[0-9a-f]{40}$")
        self.assertNotIn(SAPISID, headers["authorization"])

    async def test_the_music_headers_are_a_browser_auth_for_ytmusicapi(self) -> None:
        headers = await self.build_account({"cookies": BROWSER_COOKIES}).build_music_headers()

        client = YTMusic(headers)

        self.assertEqual(client.auth_type, AuthType.BROWSER)
        self.assertEqual(client.sapisid, SAPISID)
        self.assertEqual(client.origin, "https://music.youtube.com")

    async def test_the_music_headers_are_built_from_the_newest_cookies_the_file_of_the_account_has(self) -> None:
        account = self.build_account({"cookies": BROWSER_COOKIES})
        path = await account.get_cookies_file()
        rotated = BROWSER_COOKIES.replace(SECRET, "rotated-value")
        path.write_text(rotated, encoding="utf-8", newline="\n")

        headers = await account.build_music_headers()

        self.assertIn("SID=rotated-value", headers["cookie"])
        self.assertNotIn(SECRET, headers["cookie"])

    async def test_cookies_without_the_sapisid_say_so_without_showing_any_cookie(self) -> None:
        cookies = build_cookies([build_music_line(".youtube.com", "SID", SECRET)])

        with self.assertRaises(ValueError) as raised:
            await self.build_account({"cookies": cookies}).build_music_headers()

        self.assertIn("__Secure-3PAPISID", str(raised.exception))
        self.assertNotIn(SECRET, str(raised.exception))

    async def connect_values(self, cookies: str = SIGNED_IN_COOKIES) -> dict[str, str]:
        account = await self.connect_account(cookies)
        return account.values


if __name__ == "__main__":
    unittest.main()
