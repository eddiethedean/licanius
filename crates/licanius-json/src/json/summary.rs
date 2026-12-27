//! Every provisional subtree can contribute to just two groups of fields:
//! its root and the unbound group for extras. Stage only those two per slot.
use licanius_engine::{EngineError, ErrorCode};
use pyo3::{prelude::*, types::PyList};

type Group = [u64; ErrorCode::COUNT];

#[derive(Default)]
pub(super) struct Summary {
    groups: Vec<Group>,
    roots: usize,
    pub(super) active: Option<usize>,
}

impl Summary {
    pub fn required(roots: usize, checkpoints: usize) -> Option<usize> {
        roots
            .checked_add(1)?
            .checked_add(checkpoints.checked_mul(2)?)?
            .checked_mul(size_of::<Group>())
    }

    pub fn new(bytes: usize, checkpoints: usize) -> Result<Self, EngineError> {
        if bytes == 0 {
            return Ok(Self::default());
        }
        let n = bytes / size_of::<Group>();
        let mut groups = Vec::new();
        groups
            .try_reserve_exact(n)
            .map_err(|_| EngineError::Reservation("JSON summary"))?;
        groups.resize(n, [0; ErrorCode::COUNT]);
        Ok(Self {
            groups,
            roots: n - 1 - 2 * checkpoints,
            active: None,
        })
    }

    pub fn bytes(&self) -> usize {
        self.groups.capacity() * size_of::<Group>()
    }

    fn target(&self, field: Option<u32>) -> usize {
        match self.active {
            Some(slot) => self.roots + 1 + 2 * slot + usize::from(field.is_none()),
            None => field.map_or(self.roots, |i| i as usize),
        }
    }

    // Each addition follows the checked increase of the enclosing total.
    pub fn add(&mut self, field: Option<u32>, code: ErrorCode, count: u64) {
        if self.groups.is_empty() {
            return;
        }
        let index = self.target(field);
        self.groups[index][code as usize - 1] += count;
    }

    pub fn clear_slot(&mut self, slot: usize) {
        if self.groups.is_empty() {
            return;
        }
        let start = self.roots + 1 + 2 * slot;
        self.groups[start..start + 2].fill([0; ErrorCode::COUNT]);
    }

    pub fn commit(&mut self, slot: usize, root: u32) {
        if self.groups.is_empty() {
            return;
        }
        for (offset, field) in [Some(root), None].into_iter().enumerate() {
            let target = self.target(field);
            let index = self.roots + 1 + 2 * slot + offset;
            let pending = std::mem::replace(&mut self.groups[index], [0; ErrorCode::COUNT]);
            for (total, count) in self.groups[target].iter_mut().zip(pending) {
                *total += count;
            }
        }
    }

    pub fn render<'py, 'a>(
        &self,
        py: Python<'py>,
        name: impl Fn(usize) -> Option<&'a str>,
    ) -> PyResult<Option<Bound<'py, PyList>>> {
        if self.groups.is_empty() {
            return Ok(None);
        }
        let entries = self.groups[..=self.roots]
            .iter()
            .enumerate()
            .flat_map(|(i, group)| {
                let field = (i < self.roots).then_some(i);
                group
                    .iter()
                    .enumerate()
                    .filter(|(_, count)| **count != 0)
                    .map(move |(tag, &count)| {
                        (
                            field,
                            ErrorCode::from_tag((tag + 1) as u8).expect("error code"),
                            count,
                        )
                    })
            });
        licanius_pyo3::report::render_summary_entries(py, entries, name).map(Some)
    }
}
