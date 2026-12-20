import licanius as lc
import itertools
import operator
import signal
import subprocess
import sys

import pytest

from licanius import UInt64, ValidationModel


class Event(ValidationModel):
    id: UInt64
    unchanged: UInt64


@pytest.mark.skipif(not hasattr(signal, "ITIMER_VIRTUAL"), reason="requires a POSIX CPU timer")
@pytest.mark.parametrize("coerce_output", [False, True])
def test_native_row_scan_observes_keyboard_interrupt(coerce_output):
    # Unrelated finalizers from earlier tests can consume a pending interrupt
    # while the scan allocates normalized dictionaries.
    result = subprocess.run(
        [sys.executable, __file__, "output" if coerce_output else "report"],
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(not hasattr(signal, "ITIMER_VIRTUAL"), reason="requires a POSIX CPU timer")
def test_interrupt_during_unchanged_output_releases_every_copy():
    result = subprocess.run(
        [sys.executable, __file__, "unchanged"], capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def interrupt_unchanged_output():
    class Line(ValidationModel):
        qty: int

    schema = Line.compile()
    qty = int("1125899906842641")
    source = {"qty": qty}
    count = 1_000_000
    reader = lc.records.read([source] * count)
    original = sys.getrefcount(qty)
    copied = []

    def interrupt(_signum, _frame):
        # Wait until the validated value is held by output dictionaries.
        # The scan itself holds only a constant number of references.
        extra = sys.getrefcount(qty) - original
        if 64 < extra < count:
            signal.setitimer(signal.ITIMER_VIRTUAL, 0)
            copied.append(extra)
            raise KeyboardInterrupt

    handler = signal.signal(signal.SIGVTALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0.001, 0.001)
        reader.normalize(schema, coerce=True)
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("output materialization did not observe the interrupt")
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)
        signal.signal(signal.SIGVTALRM, handler)
    assert copied and sys.getrefcount(qty) == original
    assert source == {"qty": qty}
    assert reader.validate(schema).valid


def run_interrupt_check(coerce_output):
    schema = Event.compile()
    if coerce_output:
        unchanged = int("1125899906842641")
        row = {"id": "12345", "unchanged": unchanged}
        row_count = 1_000_000
        rows = [row] * row_count
        validate = lc.records.read(rows).normalize
        original_references = sys.getrefcount(unchanged)
        output_counts = []
    else:
        row = {"id": 1, "unchanged": 0}
        row_count = 20_000_000
        # A native iterator lets us check how far the scan went without Python
        # bytecode running between rows and handling the signal on its own.
        rows = itertools.repeat(row, row_count)
        validate = lc.records.read(rows).validate

    def interrupt(signum, frame):
        if coerce_output:
            # Every normalized dictionary retains the original unchanged value.
            output_counts.append(sys.getrefcount(unchanged) - original_references)
        raise KeyboardInterrupt

    handler = signal.signal(signal.SIGVTALRM, interrupt)
    timer = signal.setitimer(signal.ITIMER_VIRTUAL, 0)
    try:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0.02)
        validate(schema, coerce=coerce_output, options=lc.ValidationOptions(max_errors=0))
    except KeyboardInterrupt:
        pass
    else:
        raise AssertionError("native row scan finished without propagating KeyboardInterrupt")
    finally:
        signal.setitimer(signal.ITIMER_VIRTUAL, 0)
        signal.signal(signal.SIGVTALRM, handler)
        signal.setitimer(signal.ITIMER_VIRTUAL, *timer)

    if coerce_output:
        assert len(output_counts) == 1
        assert 0 < output_counts[0] < row_count
        assert sys.getrefcount(unchanged) == original_references
        assert rows[0] is rows[-1] is row
        assert row == {"id": "12345", "unchanged": unchanged}
    else:
        assert 0 < operator.length_hint(rows) < row_count


if __name__ == "__main__":
    if sys.argv[1] == "unchanged":
        interrupt_unchanged_output()
    else:
        run_interrupt_check(coerce_output=sys.argv[1] == "output")
