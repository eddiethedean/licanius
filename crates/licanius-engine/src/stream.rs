//! Row-local admission and diagnostics shared by streaming source accessors.
use crate::{ErrorCode, FailureCounts};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum StreamError {
    Memory,
    Overflow,
}
type Result<T> = std::result::Result<T, StreamError>;

pub struct Detail {
    pub row: u64,
    pub field: Option<usize>,
    pub code: ErrorCode,
    pub rule: Option<u8>,
}

/// Shared across source accessors. Admission depends on the checked count
/// before and after the row, independently of retained details.
pub struct Totals {
    pub rows: u64,
    pub skipped: u64,
    pub count: u64,
    pub details: Vec<Detail>,
    groups: Option<FailureCounts>,
    pub(crate) width: usize,
    cap: usize,
    local_cap: usize,
    pub local: Vec<Detail>,
    pub last_count: u64,
}
impl Totals {
    pub fn new(width: usize, cap: usize, summarize: bool) -> Result<Self> {
        let groups = summarize
            .then(|| FailureCounts::try_new(width, true))
            .transpose()
            .map_err(|_| StreamError::Memory)?;
        let mut details = Vec::new();
        details
            .try_reserve_exact(cap)
            .map_err(|_| StreamError::Memory)?;
        Ok(Self {
            width,
            cap,
            local_cap: 0,
            local: Vec::new(),
            last_count: 0,
            rows: 0,
            skipped: 0,
            count: 0,
            details,
            groups,
        })
    }
    pub fn capture_rows(&mut self, cap: usize) -> Result<()> {
        self.local
            .try_reserve_exact(cap)
            .map_err(|_| StreamError::Memory)?;
        self.local_cap = cap;
        Ok(())
    }
    #[inline]
    pub fn finding(
        &mut self,
        field: Option<usize>,
        code: ErrorCode,
        rule: Option<u8>,
    ) -> Result<()> {
        self.count = self.count.checked_add(1).ok_or(StreamError::Overflow)?;
        if let Some(groups) = &mut self.groups {
            groups
                .add(field, code, 1)
                .map_err(|_| StreamError::Overflow)?;
        }
        if self.local.len() < self.local_cap {
            self.local.push(Detail {
                row: self.rows,
                field,
                code,
                rule,
            });
        }
        if self.details.len() < self.cap {
            self.details.push(Detail {
                row: self.rows,
                field,
                code,
                rule,
            });
        }
        Ok(())
    }
    #[inline]
    pub fn commit(&mut self, previous: u64) -> Result<bool> {
        self.rows = self.rows.checked_add(1).ok_or(StreamError::Overflow)?;
        self.last_count = self.count - previous;
        let valid = self.count == previous;
        if !valid {
            self.skipped += 1;
        }
        Ok(valid)
    }
    pub fn summary(&self) -> impl Iterator<Item = (Option<usize>, ErrorCode, u64)> + '_ {
        self.groups.iter().flat_map(FailureCounts::entries)
    }
}
