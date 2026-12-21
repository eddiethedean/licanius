from pathlib import Path
p=Path('crates/licanius-pyo3/src/output.rs')
s=p.read_text().replace('let row = instance_dict(&row_type, key, value)?;', '''let row = row_type.call0()?.getattr(pyo3::intern!(py, "__dict__"))?.cast_into_exact::<PyDict>()?;''').replace('        (\n            output\n                .get_item(SHARED_KEYS_INITIAL_ROWS - 1)?','''        for i in 0..SHARED_KEYS_INITIAL_ROWS {
            output.get_item(i)?.cast_into_exact::<PyDict>()?.set_item(key, value)?;
        }
        (
            output
                .get_item(SHARED_KEYS_INITIAL_ROWS - 1)?''')
p.write_text(s)
