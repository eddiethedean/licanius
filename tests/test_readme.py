import re
from pathlib import Path


def test_readme_python_examples(capsys):
    readme = Path(__file__).resolve().parents[1] / "README.md"
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    assert len(examples) == 4

    # The examples deliberately share the schema and table from the quick start.
    namespace = {"__name__": "__main__"}
    outputs = []
    for number, example in enumerate(examples, start=1):
        exec(compile(example, f"README.md example {number}", "exec"), namespace)
        outputs.append(capsys.readouterr().out.splitlines())

    assert outputs[0] == ["False", "3", "1", "1 age lower_bound"]
    assert outputs[1] == ["False", "True"]
    assert outputs[2] == ["True", "False", "True"]
    arrow_required = namespace["arrow_estimate"].required_bytes
    row_required = namespace["row_estimate"].required_bytes
    assert namespace["report"].managed_bytes == arrow_required
    assert namespace["row_report"].managed_bytes == row_required
    assert outputs[3] == [str(arrow_required), str(row_required)]
