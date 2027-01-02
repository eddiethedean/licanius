"""Private protocol 2 provider for CSV input."""

from functools import partial

from licanius_api import _record_provider
from licanius_api.csv import ValidRows

from . import _csv_native as _native

check_schema_description = _native.check_schema_description
prepare_settings = _native.prepare_settings
build_output = _native.build_output
render_issue_path = _native.render_issue_path
capability_path_fits = _native.capability_path_fits
check_validation_wire = _native.check_validation_wire
new_embedded_json_parser = _native.EmbeddedJsonParser
embedded_json_workspace = _native.embedded_json_workspace
supports_repeat_output = _native.RecordPlan.SUPPORTS_REPEAT_OUTPUT
supports_strict_output = _native.RecordPlan.SUPPORTS_STRICT_OUTPUT


_plan = partial(_record_provider.create_plan, _native)
decode_embedded_json = partial(_record_provider.decode_embedded_json, _native)
open_rows = partial(_record_provider.open_rows, _native)

ADAPTER = _record_provider.RecordProvider("csv", _native)


class _ValidRows(_native.RowIterator, ValidRows):
    def close(self) -> None:
        self._clear_window()
        super().close()
