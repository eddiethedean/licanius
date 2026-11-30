from importlib.metadata import version

import licanius


def test_native_extension_imports():
    assert licanius.SCAFFOLD is True


def test_scaffold_is_not_a_release():
    assert version("licanius") == "0.0.0.dev0"
    assert not hasattr(licanius, "ValidationModel")
