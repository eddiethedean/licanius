"""Licanius reader for UTF-8 JSON documents and the shared JSON format."""

from ._canonical import JsonFormat
from ._readers import JsonReader as Reader, json as read
from ._schema import ValidationModel as _ValidationModel
from ._settings import JsonSettings as Settings


class Model(_ValidationModel):
    """Base model for JSON-family declarations."""

    __licanius_family_base__ = True


__all__ = ["JsonFormat", "Model", "Reader", "Settings", "read"]
