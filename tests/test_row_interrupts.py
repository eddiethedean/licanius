import itertools
import operator
import signal

import pytest

from licanius import UInt64, ValidationModel


class Event(ValidationModel):
    id: UInt64


@pytest.mark.skipif(not hasattr(signal, "ITIMER_VIRTUAL"), reason="requires a POSIX CPU timer")
@pytest.mark.parametrize("coerce_output", [False, True])
def test_native_row_scan_observes_keyboard_interrupt(coerce_output):
    schema = Event.compile()
    if coerce_output:
        row = {"id": "12345"}
        rows = [row] * 1_000_000
        validate = schema.coerce_rows
    else:
        row = {"id": 1}
        row_count = 20_000_000
        # A native iterator lets us check how far the scan went without Python
        # bytecode running between rows and handling the signal on its own.
        rows = itertools.repeat(row, row_count)
        validate = schema.validate_rows

    def interrupt(signum, frame):
        raise KeyboardInterrupt

    handler = signal.signal(signal.SIGVTALRM, interrupt)
    timer = signal.setitimer(signal.ITIMER_VIRTUAL, 0)
    try:
        with pytest.raises(KeyboardInterrupt):
            signal.setitimer(signal.ITIMER_VIRTUAL, 0.02)
            validate(rows, max_errors=0)
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)
        signal.signal(signal.SIGVTALRM, handler)
        signal.setitimer(signal.ITIMER_VIRTUAL, *timer)

    if coerce_output:
        assert rows[0] is rows[-1] is row
        assert row == {"id": "12345"}
    else:
        assert 0 < operator.length_hint(rows) < row_count
