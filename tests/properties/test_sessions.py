from contextlib import contextmanager

import licanius as lc
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule
from licanius_records import RecordsReader


class Entry(lc.ValidationModel):
    x: lc.Field = lc.Int64().where(lc.Ge(0))


class SessionMachine(RuleBasedStateMachine):
    @initialize(
        reusable=st.booleans(),
        reopenable=st.booleans(),
        values=st.lists(st.integers(-1, 1), max_size=4),
    )
    def start(self, reusable, reopenable, values):
        self.actual = []
        self.expected = []
        self.policy = reusable, reopenable
        self.session = None
        self.used = False
        self.spent = False
        self.values = values
        log = self.actual

        class CountedRows:
            def __iter__(self):
                for value in values:
                    log.append(("pull", value))
                    yield {"x": value}

        class Counted(RecordsReader):
            @contextmanager
            def open_source(self):
                log.append("open")
                try:
                    yield CountedRows()
                finally:
                    log.append("close")

        Counted.reusable, Counted.reopenable = self.policy
        self.reader = Counted()

    @rule(managed=st.booleans())
    def open(self, managed):
        enter = self.reader.__enter__ if managed else self.reader.open
        if self.session is not None:
            with pytest.raises(lc.ReaderStateError):
                enter()
        elif self.used and not self.policy[1]:
            with pytest.raises(lc.ReaderExhaustedError):
                enter()
        else:
            assert enter() is self.reader
            self.expected.append("open")
            self.session = "managed" if managed else "manual"
            self.used, self.spent = True, False

    @rule(manual=st.booleans())
    def close(self, manual):
        if not manual and self.session != "managed":
            return
        if manual and self.session == "managed":
            with pytest.raises(lc.ReaderStateError):
                self.reader.close()
            return
        if manual:
            self.reader.close()
        else:
            self.reader.__exit__(None, None, None)
        if self.session is not None:
            self.expected.append("close")
        self.session = None

    @rule(normalize=st.booleans())
    def execute(self, normalize):
        method = self.reader.normalize if normalize else self.reader.validate
        automatic = self.session is None
        exhausted = (
            self.used and not self.policy[1]
            if automatic
            else self.spent and not self.policy[0]
        )
        if exhausted:
            with pytest.raises(lc.ReaderExhaustedError):
                method(Entry)
            return
        if automatic:
            self.expected.append("open")
        self.expected.extend(("pull", value) for value in self.values)
        result = method(Entry)
        report = result[0] if normalize else result
        assert report.error_count == sum(value < 0 for value in self.values)
        assert report.rows_examined == len(self.values)
        if normalize:
            assert result[1] == (
                [{"x": value} for value in self.values] if report.valid else None
            )
        if automatic:
            self.expected.append("close")
        self.used, self.spent = True, True

    @rule()
    def inspect(self):
        assert self.reader.check_support(Entry).supported
        assert self.reader.estimate_workspace(Entry).required_bytes > 0

    @invariant()
    def check_state(self):
        reusable, reopenable = self.policy
        assert self.reader.is_open is (self.session is not None)
        assert self.reader.exhausted is (
            self.used and not reopenable
            if self.session is None
            else self.spent and not reusable
        )
        assert self.actual == self.expected

    def teardown(self):
        if self.session is not None:
            self.close(manual=self.session == "manual")
            self.check_state()


TestReaderSessions = SessionMachine.TestCase


@given(
    failure=st.sampled_from(("entry", "first_pull", "rewind", "exit", "read_and_exit")),
    rows=st.integers(0, 5),
)
@example(failure="read_and_exit", rows=1)
def test_failure_trace(failure, rows):
    trace = []

    class Values:
        def __iter__(self):
            first = "iterate" not in trace
            trace.append("iterate")
            if failure == "rewind" and not first:
                raise OSError("rewind")
            yield from ({"x": 1} for _ in range(rows))
            if failure in ("first_pull", "read_and_exit"):
                raise OSError("read")

    class Reader(RecordsReader):
        reusable = True
        reopenable = True

        @contextmanager
        def open_source(self):
            trace.append("open")
            if failure == "entry":
                raise OSError("open")
            try:
                yield Values()
            finally:
                trace.append("close")
                if failure in ("exit", "read_and_exit"):
                    raise OSError("close")

    reader = Reader()
    if failure == "entry":
        with pytest.raises(OSError, match="open"):
            reader.validate(Entry)
        assert trace == ["open"] and not reader.exhausted
    elif failure in ("exit", "read_and_exit"):
        with pytest.raises(OSError, match="close") as caught:
            reader.validate(Entry)
        if failure == "read_and_exit":
            assert isinstance(caught.value.__cause__, lc.ProducerError)
            assert isinstance(caught.value.__cause__.__cause__, OSError)
        assert trace == ["open", "iterate", "close"]
    else:
        with reader:
            if failure == "rewind":
                assert reader.validate(Entry).valid
            with pytest.raises(lc.ProducerError):
                reader.validate(Entry)
            assert reader.exhausted
            with pytest.raises(lc.ReaderStateError, match="session failed"):
                reader.normalize(Entry)
        assert trace == ["open"] + ["iterate"] * (2 if failure == "rewind" else 1) + [
            "close"
        ]
    assert not reader.is_open


@pytest.mark.parametrize("reusable", [False, True])
@pytest.mark.parametrize("reopenable", [False, True])
def test_session_policy_fixed_trace(reusable, reopenable):
    machine = SessionMachine()
    try:
        machine.start(reusable, reopenable, [-1])
        machine.open(managed=True)
        machine.execute(normalize=False)
        machine.execute(normalize=True)
        machine.close(manual=False)
        machine.inspect()
        machine.open(managed=False)
        machine.execute(normalize=True)
        machine.check_state()
    finally:
        machine.teardown()
