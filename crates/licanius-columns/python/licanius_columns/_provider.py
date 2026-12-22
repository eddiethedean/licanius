"""Private protocol 2 provider for exact Python columns."""

from functools import partial

from licanius_api import _record_provider

from . import _columns_native as _native

check_schema_description = _native.check_schema_description
prepare_settings = _native.prepare_settings
build_output = _native.build_output
render_issue_path = _native.render_issue_path
capability_path_fits = _native.capability_path_fits
check_validation_wire = _native.check_validation_wire
new_embedded_json_parser = _native.EmbeddedJsonParser
embedded_json_workspace = _native.embedded_json_workspace
decode_embedded_json = partial(_record_provider.decode_embedded_json, _native)
open_rows = partial(_record_provider.open_rows, _native)
column_rows = _native.ColumnRows
flat_output = _native.FlatOutput

ADAPTER = _record_provider.RecordProvider("columns", _native)
