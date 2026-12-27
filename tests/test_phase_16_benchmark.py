"""Every valid IPC normalization must pass the independent oracle."""

import pytest

pa = pytest.importorskip("pyarrow")


@pytest.mark.parametrize("bad_first", [False, True])
def test_node_ipc_checks_every_sample(tmp_path, bad_first):
    from benchmarks.run_phase_16 import check_node_ipc

    seen = []
    for summary in (0, 1):
        for cap in (0, 100):
            for repeat in range(2):
                value = -1 if bad_first and (summary, cap, repeat) == (0, 0, 0) else 1
                table = pa.table({"id": [value]})
                path = tmp_path / f"node-{summary}-{cap}-{repeat}.arrow"
                with path.open("wb") as stream, pa.ipc.new_stream(stream, table.schema) as writer:
                    writer.write_table(table)

    def check(table):
        seen.append(table.column(0)[0].as_py())
        assert seen[-1] == 1

    if bad_first:
        with pytest.raises(AssertionError):
            check_node_ipc(tmp_path, 2, check)
        assert seen == [-1]
    else:
        check_node_ipc(tmp_path, 2, check)
        assert seen == [1] * 8
