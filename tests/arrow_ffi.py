"""Release counters for live Arrow C Data and C Stream exports."""

import ctypes


class _CArrowArray(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_int64),
        ("null_count", ctypes.c_int64),
        ("offset", ctypes.c_int64),
        ("n_buffers", ctypes.c_int64),
        ("n_children", ctypes.c_int64),
        ("buffers", ctypes.c_void_p),
        ("children", ctypes.c_void_p),
        ("dictionary", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


class _CArrowSchema(ctypes.Structure):
    _fields_ = [
        ("format", ctypes.c_void_p),
        ("name", ctypes.c_void_p),
        ("metadata", ctypes.c_void_p),
        ("flags", ctypes.c_int64),
        ("n_children", ctypes.c_int64),
        ("children", ctypes.c_void_p),
        ("dictionary", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


class _CArrowArrayStream(ctypes.Structure):
    _fields_ = [
        ("get_schema", ctypes.c_void_p),
        ("get_next", ctypes.c_void_p),
        ("get_last_error", ctypes.c_void_p),
        ("release", ctypes.c_void_p),
        ("private_data", ctypes.c_void_p),
    ]


def _count_arrow_capsule_release(capsule, capsule_name, layout):
    """Wrap a valid producer callback to count release without changing its work."""
    get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    get_pointer.restype = ctypes.c_void_p
    pointer = get_pointer(capsule, capsule_name)
    raw = layout.from_address(pointer)
    release_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
    original_release = release_type(raw.release)
    calls = [0]

    def counted_release(address):
        calls[0] += 1
        original_release(address)

    wrapper = release_type(counted_release)
    raw.release = ctypes.cast(wrapper, ctypes.c_void_p).value
    return calls, wrapper


def _count_arrow_stream_batch_releases(exported):
    """Count releases of each live array returned by a valid stream."""
    get_pointer = ctypes.pythonapi.PyCapsule_GetPointer
    get_pointer.argtypes = [ctypes.py_object, ctypes.c_char_p]
    get_pointer.restype = ctypes.c_void_p
    raw_stream = _CArrowArrayStream.from_address(get_pointer(exported, b"arrow_array_stream"))
    get_next_type = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
    release_type = ctypes.CFUNCTYPE(None, ctypes.c_void_p)
    original_get_next = get_next_type(raw_stream.get_next)
    records = []

    def count_next(stream, out):
        status = original_get_next(stream, out)
        raw = _CArrowArray.from_address(out)
        if status == 0 and raw.release:
            original_release = release_type(raw.release)
            count = [0]

            def release(address):
                count[0] += 1
                original_release(address)

            wrapper = release_type(release)
            records.append((count, wrapper))
            raw.release = ctypes.cast(wrapper, ctypes.c_void_p).value
        return status

    wrapped_next = get_next_type(count_next)
    raw_stream.get_next = ctypes.cast(wrapped_next, ctypes.c_void_p).value
    return records, wrapped_next


class TrackedArrowStream:
    """Hold a producer and its callback wrappers across a validation call."""

    def __init__(self, reader):
        self._reader = reader
        self._capsule = reader.__arrow_c_stream__()
        self._stream_calls, self._release_callback = _count_arrow_capsule_release(
            self._capsule, b"arrow_array_stream", _CArrowArrayStream
        )
        self._batches, self._get_next_callback = _count_arrow_stream_batch_releases(self._capsule)

    def __arrow_c_stream__(self, requested_schema=None):
        return self._capsule

    @property
    def stream_releases(self):
        return self._stream_calls[0]

    @property
    def batch_releases(self):
        return tuple(count[0] for count, _ in self._batches)
