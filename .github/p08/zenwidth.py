from pathlib import Path
import sys
p=Path('crates/licanius-records/src/rows/mod.rs')
s=p.read_text()
s=s.replace('const WIDTH: usize = 8;', 'const WIDTH: usize = '+{'two':'2','four':'4','six':'6'}[sys.argv[1]]+';')
p.write_text(s)
