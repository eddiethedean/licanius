//! Sequential input with enough lookahead to parse one bounded record.
use std::{
    fs::File,
    io::{ErrorKind, Read},
    path::PathBuf,
};

use pyo3::{exceptions::PyValueError, prelude::*};

use crate::{reserve, workspace_overflow};

pub enum Input<'a> {
    Bytes(&'a [u8]),
    File(FileWindow),
}

impl Input<'_> {
    pub fn window(&mut self, py: Python<'_>) -> PyResult<&[u8]> {
        match self {
            Self::Bytes(bytes) => Ok(bytes),
            Self::File(file) => file.window(py),
        }
    }

    pub fn advance(&mut self, bytes: usize) {
        match self {
            Self::Bytes(remaining) => *remaining = &remaining[bytes..],
            Self::File(file) => file.start += bytes,
        }
    }

    pub fn capacity_bytes(&self) -> usize {
        match self {
            Self::Bytes(_) => 0,
            Self::File(file) => file.buffer.capacity(),
        }
    }
}

pub struct FileWindow {
    file: File,
    buffer: Vec<u8>,
    start: usize,
    end: usize,
    eof: bool,
    record_bytes: usize,
    chunk_bytes: usize,
}

impl FileWindow {
    pub fn required_bytes(record_bytes: usize, chunk_bytes: usize) -> PyResult<usize> {
        if chunk_bytes == 0 {
            return Err(PyValueError::new_err("chunk_bytes must be positive"));
        }
        record_bytes
            .checked_add(chunk_bytes)
            .ok_or_else(workspace_overflow)
    }

    pub fn open(
        py: Python<'_>,
        path: PathBuf,
        record_bytes: usize,
        chunk_bytes: usize,
    ) -> PyResult<Self> {
        let capacity = Self::required_bytes(record_bytes, chunk_bytes)?;
        let mut buffer = reserve(capacity)?;
        buffer.resize(capacity, 0);
        let file = py.detach(|| File::open(path))?;
        Ok(Self {
            file,
            buffer,
            start: 0,
            end: 0,
            eof: false,
            record_bytes,
            chunk_bytes,
        })
    }

    fn window(&mut self, py: Python<'_>) -> PyResult<&[u8]> {
        if !self.eof && self.end - self.start <= self.record_bytes {
            // Extra lookahead distinguishes an exact-limit record at EOF
            // from a longer record, including a split CRLF.
            self.buffer.copy_within(self.start..self.end, 0);
            self.end -= self.start;
            self.start = 0;
            while self.end <= self.record_bytes {
                let destination = &mut self.buffer[self.end..self.end + self.chunk_bytes];
                let file = &mut self.file;
                match py.detach(|| file.read(destination)) {
                    Ok(0) => {
                        self.eof = true;
                        break;
                    }
                    Ok(bytes) => self.end += bytes,
                    Err(error) if error.kind() == ErrorKind::Interrupted => py.check_signals()?,
                    Err(error) => return Err(error.into()),
                }
            }
        }
        Ok(&self.buffer[self.start..self.end])
    }
}
