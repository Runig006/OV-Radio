import json
from typing import Any
from xml.etree import ElementTree

from fastapi import Response

from ov_radio.version import APP_VERSION

from .subsonic_call import FORMAT_JSON
from .subsonic_error import SubsonicError

SUBSONIC_NAMESPACE = "http://subsonic.org/restapi"
SUBSONIC_API_VERSION = "1.16.1"
SERVER_TYPE = "ov-radio"
ROOT_TAG = "subsonic-response"
XML_DECLARATION = '<?xml version="1.0" encoding="UTF-8"?>\n'

# The XML answers use the Subsonic namespace as the default one, as the clients expect it
ElementTree.register_namespace("", SUBSONIC_NAMESPACE)


def build_envelope(status: str) -> dict[str, Any]:
    envelope: dict[str, Any] = {
        "status": status,
        "version": SUBSONIC_API_VERSION,
        "type": SERVER_TYPE,
        "serverVersion": APP_VERSION,
        "openSubsonic": True,
    }
    return envelope


def build_ok_envelope(payload: dict[str, Any]) -> dict[str, Any]:
    envelope = build_envelope("ok")
    envelope.update(payload)
    return envelope


def build_failed_envelope(error: SubsonicError) -> dict[str, Any]:
    envelope = build_envelope("failed")
    envelope["error"] = {
        "code": error.code,
        "message": error.message,
    }
    return envelope


def render_ok_response(format_name: str, payload: dict[str, Any]) -> Response:
    return render_envelope_response(format_name, build_ok_envelope(payload))


def render_failed_response(format_name: str, error: SubsonicError) -> Response:
    return render_envelope_response(format_name, build_failed_envelope(error))


def render_envelope_response(format_name: str, envelope: dict[str, Any]) -> Response:
    # Always HTTP 200: the status inside the envelope tells the answer
    if format_name == FORMAT_JSON:
        content = build_json_text(envelope)
        return Response(content=content, media_type="application/json")
    content = build_xml_text(envelope)
    return Response(content=content, media_type="application/xml")


def build_json_text(envelope: dict[str, Any]) -> str:
    document: dict[str, Any] = {
        ROOT_TAG: envelope,
    }
    return json.dumps(document)


def build_xml_text(envelope: dict[str, Any]) -> str:
    root = ElementTree.Element(qualify_tag(ROOT_TAG))
    fill_xml_element(root, envelope)
    return XML_DECLARATION + ElementTree.tostring(root, encoding="unicode")


def qualify_tag(name: str) -> str:
    return f"{{{SUBSONIC_NAMESPACE}}}{name}"


def fill_xml_element(element: ElementTree.Element, values: dict[str, Any]) -> None:
    # Scalars are attributes, a dict is a child named by its key, and each item of a list is a child named by its key
    for key, value in values.items():
        if value is None:
            continue
        if isinstance(value, dict):
            child = ElementTree.SubElement(element, qualify_tag(key))
            fill_xml_element(child, value)
        elif isinstance(value, list):
            for item in value:
                add_xml_list_item(element, key, item)
        else:
            element.set(key, format_xml_value(value))


def add_xml_list_item(element: ElementTree.Element, key: str, item: Any) -> None:
    child = ElementTree.SubElement(element, qualify_tag(key))
    if isinstance(item, dict):
        fill_xml_element(child, item)
    else:
        child.text = format_xml_value(item)


def format_xml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)
