//! Measure capture map operations in the native integration tests.
use std::cell::Cell;
use std::hash::{BuildHasher, RandomState};

thread_local! {
    static HASHES: Cell<usize> = const { Cell::new(0) };
}

pub fn take_hash_count() -> usize {
    HASHES.take()
}

#[derive(Clone, Debug, Default)]
pub(super) struct CaptureHashState(RandomState);

impl BuildHasher for CaptureHashState {
    type Hasher = <RandomState as BuildHasher>::Hasher;

    fn build_hasher(&self) -> Self::Hasher {
        HASHES.set(HASHES.get() + 1);
        self.0.build_hasher()
    }
}
