import licanius as lc
import pytest

from licanius import ProducerError, UInt64, UnsupportedInputError, ValidationModel


class Event(ValidationModel):
    id: UInt64


class FailingDescriptor:
    def __init__(self, failure, class_failure=None):
        self.failure = failure
        self.class_failure = class_failure
        self.class_accesses = 0
        self.instance_accesses = 0

    def __get__(self, obj, owner):
        if obj is None:
            self.class_accesses += 1
            if self.class_failure is not None:
                raise self.class_failure
            raise AttributeError("instance required")
        self.instance_accesses += 1
        raise self.failure


@pytest.mark.parametrize("operation, protocol", [
    ("validate", "__arrow_c_stream__"),
    ("check_schema", "__arrow_c_schema__"),
])
@pytest.mark.parametrize("class_exporter", [False, True], ids=["instance", "class"])
def test_inherited_arrow_descriptor_failure_preserves_cause(
    operation, protocol, class_exporter
):
    import pyarrow as pa

    failure = AttributeError("producer initialization failed")
    descriptor = FailingDescriptor(failure, class_failure=failure if class_exporter else None)
    base = type("Producer", (), {protocol: descriptor})
    fallback_calls = []

    class Source(base):
        @classmethod
        def __arrow_c_array__(cls):
            fallback_calls.append(True)
            return pa.record_batch([pa.array([10], pa.uint64())], names=["id"]).__arrow_c_array__()

    source = Source if class_exporter else Source()
    with pytest.raises(ProducerError) as error:
        reader = lc.arrow.read(source)
        if operation == "check_schema":
            reader.check_schema(Event, source)
        else:
            reader.validate(Event)
    assert error.value.__cause__ is failure
    assert descriptor.class_accesses == int(class_exporter)
    assert descriptor.instance_accesses == int(not class_exporter)
    assert not fallback_calls


@pytest.mark.parametrize("operation, protocol", [
    ("validate", "__arrow_c_stream__"),
    ("check_schema", "__arrow_c_schema__"),
])
def test_arrow_descriptor_can_remove_itself_without_hiding_failure(operation, protocol):
    import pyarrow as pa

    failure = AttributeError("failed after removing the producer descriptor")
    accesses = []
    fallback_calls = []

    class SelfRemovingDescriptor:
        def __get__(self, instance, owner):
            accesses.append(instance)
            delattr(owner, protocol)
            raise failure

    class Source:
        def __arrow_c_array__(self):
            fallback_calls.append(True)
            return pa.record_batch([pa.array([10], pa.uint64())], names=["id"]).__arrow_c_array__()

    setattr(Source, protocol, SelfRemovingDescriptor())
    source = Source()
    with pytest.raises(ProducerError) as error:
        reader = lc.arrow.read(source)
        if operation == "check_schema":
            reader.check_schema(Event, source)
        else:
            reader.validate(Event)
    assert error.value.__cause__ is failure
    assert accesses == [source]
    assert protocol not in vars(Source)
    assert not fallback_calls


def test_arrow_descriptor_installed_during_lookup_keeps_original_failure():
    import pyarrow as pa

    failure = AttributeError("failed after installing the producer descriptor")
    fallback_calls = []
    batch = pa.record_batch([pa.array([10], pa.uint64())], names=["id"])

    class Source:
        def __getattr__(self, name):
            if name == "__arrow_c_stream__":
                type(self).__arrow_c_stream__ = lambda self: batch.__arrow_c_stream__()
                raise failure
            raise AttributeError(name)

        def __arrow_c_array__(self):
            fallback_calls.append(True)
            return batch.__arrow_c_array__()

    with pytest.raises(ProducerError) as error:
        lc.arrow.read(Source()).validate(Event.compile())
    assert error.value.__cause__ is failure
    assert not fallback_calls


def test_iterator_descriptor_failure_preserves_cause():
    failure = TypeError("iterator initialization failed")
    descriptor = FailingDescriptor(failure)

    class Source:
        __iter__ = descriptor

    with pytest.raises(ProducerError) as error:
        lc.records.read(Source()).validate(Event.compile())
    assert error.value.__cause__ is failure
    assert descriptor.class_accesses == 0
    assert descriptor.instance_accesses == 1


def test_explicitly_disabled_iterator_does_not_fall_back_to_getitem():
    class Source:
        __iter__ = None

        def __getitem__(self, index):
            raise AssertionError("disabled iterators cannot use sequence fallback")

    with pytest.raises(UnsupportedInputError):
        lc.records.read(Source()).validate(Event.compile())
