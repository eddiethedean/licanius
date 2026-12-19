"""Exercise the installed checker without optional providers or their sources."""

from concurrent.futures import ThreadPoolExecutor
from typing import Annotated

import licanius as lc
import pytest
from licanius_api._compiler import describe_model
from licanius_api._dataset import lower_dataset_rules
from licanius_records._provider import check_schema_description




def test_checker_rejects_inconsistent_nested_declaration():
    fields = [("leaf", "Int64", False, None, None, ())]
    with pytest.raises(ValueError, match="unknown compiled field"):
        check_schema_description(
            fields, nested_tree=("struct", (("value", ("nullable", False, ("scalar", 1))),)),
        )


