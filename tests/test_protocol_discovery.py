import pytest

from licanius import ProducerError, UInt64, UnsupportedInputError, ValidationModel


class Event(ValidationModel):
    id: UInt64


class FailingDescriptor:
    def __init__(self, failure):
        self.failure = failure
        self.class_accesses = 0
        self.instance_accesses = 0

    def __get__(self, obj, owner):
        if obj is None:
            self.class_accesses += 1
            raise AttributeError("instance required")
        self.instance_accesses += 1
        raise self.failure


@pytest.mark.parametrize("operation, protocol", [
    ("validate_many", "__arrow_c_stream__"),
    ("check_schema", "__arrow_c_schema__"),
])
def test_inherited_arrow_descriptor_failure_preserves_cause(operation, protocol):
    import pyarrow as pa

    failure = AttributeError("producer initialization failed")
    descriptor = FailingDescriptor(failure)
    base = type("Producer", (), {protocol: descriptor})
    fallback_calls = []

    class Source(base):
        def __arrow_c_array__(self):
            fallback_calls.append(True)
            return pa.record_batch([pa.array([10], pa.uint64())], names=["id"]).__arrow_c_array__()

    with pytest.raises(ProducerError) as error:
        getattr(Event.compile(), operation)(Source())
    assert error.value.__cause__ is failure
    assert descriptor.class_accesses == 0
    assert descriptor.instance_accesses == 1
    assert not fallback_calls


def test_iterator_descriptor_failure_preserves_cause():
    failure = TypeError("iterator initialization failed")
    descriptor = FailingDescriptor(failure)

    class Source:
        __iter__ = descriptor

    with pytest.raises(ProducerError) as error:
        Event.compile().validate_rows(Source())
    assert error.value.__cause__ is failure
    assert descriptor.class_accesses == 0
    assert descriptor.instance_accesses == 1


def test_explicitly_disabled_iterator_does_not_fall_back_to_getitem():
    class Source:
        __iter__ = None

        def __getitem__(self, index):
            raise AssertionError("disabled iterators cannot use sequence fallback")

    with pytest.raises(UnsupportedInputError):
        Event.compile().validate_rows(Source())
