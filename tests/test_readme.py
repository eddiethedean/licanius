import re
from pathlib import Path


def test_readme_python_examples(capsys):
    readme = Path(__file__).resolve().parents[1] / "README.md"
    examples = re.findall(r"```python\n(.*?)\n```", readme.read_text(encoding="utf-8"), re.S)
    assert len(examples) == 3

    # The examples deliberately share the schema and table from the quick start.
    namespace = {"__name__": "__main__"}
    outputs = []
    for number, example in enumerate(examples, start=1):
        exec(compile(example, f"README.md example {number}", "exec"), namespace)
        outputs.append(capsys.readouterr().out.splitlines())

    assert outputs[0] == ["False", "3", "1", "1 age lower_bound"]
    required = namespace["estimate"].required_bytes
    assert namespace["report"].managed_bytes == required
    assert outputs[1] == [str(required), str(required)]
    assert outputs[2] == ["True"]
