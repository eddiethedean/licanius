import pytest


@pytest.fixture
def track_arrow_stream():
    from arrow_ffi import TrackedArrowStream

    return TrackedArrowStream
