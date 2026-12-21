from pathlib import Path

p = Path("crates/licanius-records/src/rows/nested.rs")
s = p.read_text()
start = s.index("        let mut items = [None, None];", s.index("    fn match_items"))
end = s.index("\n    }", start)
s = s[:start] + '''        let mut entries = value.iter();
        let Some((key, first)) = entries.next() else {
            return Ok(None);
        };
        let Ok(key) = key.cast_exact::<PyString>() else {
            return Ok(None);
        };
        let Some(index) = lookup_key(key, max_key_chars, |name| {
            if name == self.0.name(fields[0].name_id) {
                Some(0)
            } else if fields.len() == 2 && name == self.0.name(fields[1].name_id) {
                Some(1)
            } else {
                None
            }
        })? else {
            return Ok(None);
        };
        if fields.len() == 1 {
            return Ok(entries.next().is_none().then_some([Some(first), None]));
        }
        let Some((key, second)) = entries.next() else {
            return Ok(None);
        };
        let Ok(key) = key.cast_exact::<PyString>() else {
            return Ok(None);
        };
        let other = &fields[1 - index];
        if lookup_key(key, max_key_chars, |name| {
            (name == self.0.name(other.name_id)).then_some(0)
        })?.is_none() || entries.next().is_some() {
            return Ok(None);
        }
        Ok(Some(if index == 0 {
            [Some(first), Some(second)]
        } else {
            [Some(second), Some(first)]
        }))''' + s[end:]
p.write_text(s)
