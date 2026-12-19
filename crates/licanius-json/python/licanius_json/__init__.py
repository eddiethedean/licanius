"""Licanius reader for UTF-8 JSON documents and the shared JSON format."""

from licanius_api import JsonReader, JsonSettings, json
from licanius_api import ValidationModel as _ValidationModel
from licanius_api._canonical import JsonFormat


class Model(_ValidationModel):
    """Base model for JSON-family declarations."""

    __licanius_family_base__ = True


__all__ = ["JsonFormat", "JsonReader", "JsonSettings", "Model", "json"]
