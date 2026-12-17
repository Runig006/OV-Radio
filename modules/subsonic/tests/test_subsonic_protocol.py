import json
import unittest
from xml.etree import ElementTree

from ov_radio.version import APP_VERSION

from ..protocol.subsonic_call import (
    FORMAT_JSON,
    FORMAT_XML,
    SubsonicCall,
    merge_request_params,
    pick_response_format,
)
from ..protocol.subsonic_error import (
    ERROR_GENERIC,
    ERROR_MISSING_PARAMETER,
    ERROR_NOT_FOUND,
    SubsonicError,
)
from ..protocol.subsonic_id import (
    ALBUM_KIND,
    SONG_KIND,
    SubsonicId,
    make_subsonic_id,
    parse_id_of_kind,
    parse_subsonic_id,
)
from ..protocol.subsonic_response import (
    SUBSONIC_NAMESPACE,
    render_failed_response,
    render_ok_response,
)

XML_NAMESPACE = "{" + SUBSONIC_NAMESPACE + "}"


def make_call(params: dict[str, str]) -> SubsonicCall:
    # The session and the request are not used by the parameter readers
    return SubsonicCall(params=params, session=None, request=None, user=None)


class SubsonicIdTest(unittest.TestCase):

    def test_song_id_is_made_with_its_kind(self) -> None:
        self.assertEqual(make_subsonic_id(SONG_KIND, 12), "so-12")

    def test_parse_gives_back_kind_and_number(self) -> None:
        self.assertEqual(parse_subsonic_id("al-3"), SubsonicId(kind=ALBUM_KIND, number=3))

    def test_unknown_kind_is_error_70(self) -> None:
        with self.assertRaises(SubsonicError) as context:
            parse_subsonic_id("xx-1")
        self.assertEqual(context.exception.code, ERROR_NOT_FOUND)

    def test_id_without_number_is_error_70(self) -> None:
        for text in ["so", "so-", "so-1x", "so--1", "so-1-2", ""]:
            with self.assertRaises(SubsonicError) as context:
                parse_subsonic_id(text)
            self.assertEqual(context.exception.code, ERROR_NOT_FOUND, text)

    def test_parse_id_of_other_kind_is_error_70(self) -> None:
        with self.assertRaises(SubsonicError) as context:
            parse_id_of_kind("al-3", SONG_KIND)
        self.assertEqual(context.exception.code, ERROR_NOT_FOUND)

    def test_parse_id_of_its_kind_gives_the_number(self) -> None:
        self.assertEqual(parse_id_of_kind("al-3", ALBUM_KIND), 3)


class SubsonicCallTest(unittest.TestCase):

    def test_form_values_go_over_the_query_values(self) -> None:
        query_params = {
            "u": "alex",
            "p": "one",
        }
        expected = {
            "u": "alex",
            "p": "two",
            "c": "client",
        }
        params = merge_request_params(query_params, "p=two&c=client")
        self.assertEqual(params, expected)

    def test_without_body_the_query_values_stay(self) -> None:
        self.assertEqual(merge_request_params({"u": "alex"}, None), {"u": "alex"})

    def test_missing_required_param_is_error_10(self) -> None:
        with self.assertRaises(SubsonicError) as context:
            make_call({}).get_required_param("id")
        self.assertEqual(context.exception.code, ERROR_MISSING_PARAMETER)

    def test_required_param_gives_its_value(self) -> None:
        self.assertEqual(make_call({"id": "so-1"}).get_required_param("id"), "so-1")

    def test_missing_optional_param_is_none(self) -> None:
        self.assertIsNone(make_call({}).get_optional_param("id"))

    def test_missing_int_param_is_none(self) -> None:
        self.assertIsNone(make_call({}).get_int_param("size"))

    def test_int_param_gives_the_number(self) -> None:
        self.assertEqual(make_call({"size": "25"}).get_int_param("size"), 25)

    def test_required_int_param_gives_the_number(self) -> None:
        self.assertEqual(make_call({"size": "7"}).get_required_int_param("size"), 7)

    def test_int_param_that_is_not_a_number_is_error_0(self) -> None:
        with self.assertRaises(SubsonicError) as context:
            make_call({"size": "many"}).get_int_param("size")
        self.assertEqual(context.exception.code, ERROR_GENERIC)

    def test_format_is_xml_when_missing(self) -> None:
        self.assertEqual(pick_response_format({}), FORMAT_XML)

    def test_format_json_is_json(self) -> None:
        self.assertEqual(pick_response_format({"f": "json"}), FORMAT_JSON)

    def test_unknown_format_is_error_0(self) -> None:
        with self.assertRaises(SubsonicError) as context:
            pick_response_format({"f": "yaml"})
        self.assertEqual(context.exception.code, ERROR_GENERIC)


class SubsonicResponseTest(unittest.TestCase):

    def test_ok_json_has_the_envelope_and_the_payload(self) -> None:
        response = render_ok_response(FORMAT_JSON, {"license": {"valid": True}})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "application/json")
        root = json.loads(response.body)["subsonic-response"]
        self.assertEqual(root["status"], "ok")
        self.assertEqual(root["version"], "1.16.1")
        self.assertEqual(root["type"], "ov-radio")
        self.assertEqual(root["serverVersion"], APP_VERSION)
        self.assertIs(root["openSubsonic"], True)
        self.assertEqual(root["license"], {"valid": True})

    def test_ok_xml_has_the_namespace_attributes_and_nested_items(self) -> None:
        payload = {
            "artists": {
                "ignoredArticles": "",
                "index": [
                    {
                        "name": "M",
                        "artist": [
                            {
                                "id": "ar-5",
                                "name": "Mägo de Oz",
                            },
                        ],
                    },
                ],
            },
        }
        response = render_ok_response(FORMAT_XML, payload)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.media_type, "application/xml")
        root = ElementTree.fromstring(response.body)
        self.assertEqual(root.tag, XML_NAMESPACE + "subsonic-response")
        self.assertEqual(root.get("status"), "ok")
        self.assertEqual(root.get("openSubsonic"), "true")
        artist = root.find(f"{XML_NAMESPACE}artists/{XML_NAMESPACE}index/{XML_NAMESPACE}artist")
        self.assertEqual(artist.get("name"), "Mägo de Oz")
        self.assertEqual(artist.get("id"), "ar-5")

    def test_xml_uses_the_subsonic_namespace_as_default(self) -> None:
        response = render_ok_response(FORMAT_XML, {})
        self.assertIn(b'xmlns="http://subsonic.org/restapi"', response.body)

    def test_failed_json_has_status_failed_and_the_error(self) -> None:
        error = SubsonicError(ERROR_NOT_FOUND, "Song 9 not found")
        response = render_failed_response(FORMAT_JSON, error)
        self.assertEqual(response.status_code, 200)
        root = json.loads(response.body)["subsonic-response"]
        self.assertEqual(root["status"], "failed")
        expected = {
            "code": 70,
            "message": "Song 9 not found",
        }
        self.assertEqual(root["error"], expected)

    def test_failed_xml_has_status_failed_and_the_error(self) -> None:
        error = SubsonicError(ERROR_MISSING_PARAMETER, "Required parameter 'u' is missing")
        response = render_failed_response(FORMAT_XML, error)
        self.assertEqual(response.status_code, 200)
        root = ElementTree.fromstring(response.body)
        self.assertEqual(root.get("status"), "failed")
        error_element = root.find(XML_NAMESPACE + "error")
        self.assertEqual(error_element.get("code"), "10")
        self.assertEqual(error_element.get("message"), "Required parameter 'u' is missing")


if __name__ == "__main__":
    unittest.main()
