//! Call-owned cache storage for repeated Arrow dictionary values.
use std::mem::size_of;

use crate::{CoreError, ErrorCode};

pub(crate) const KEYED_CACHE_SLOTS: usize = 64;
pub(crate) const DENSE_CACHE_SLOTS: usize = 128;

pub(crate) type Outcome = Option<Option<ErrorCode>>;

pub(crate) struct CacheStorage {
    pub(crate) keys: [usize; KEYED_CACHE_SLOTS],
    pub(crate) outcomes: [Outcome; DENSE_CACHE_SLOTS],
}

#[derive(Default)]
pub(crate) struct DictionaryCache(pub(crate) Vec<CacheStorage>);

impl std::fmt::Debug for DictionaryCache {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("DictionaryCache")
            .field("bytes", &self.bytes())
            .finish()
    }
}

impl DictionaryCache {
    pub(crate) const RESERVED_BYTES: usize = if cfg!(feature = "dictionary-uncached") {
        0
    } else {
        size_of::<CacheStorage>()
    };

    pub(crate) fn try_new() -> Result<Self, CoreError> {
        let mut storage = Vec::new();
        if Self::RESERVED_BYTES != 0 {
            storage
                .try_reserve_exact(1)
                .map_err(|_| CoreError::Reservation("could not reserve dictionary outcomes"))?;
            storage.push(CacheStorage {
                keys: [usize::MAX; KEYED_CACHE_SLOTS],
                outcomes: [None; DENSE_CACHE_SLOTS],
            });
        }
        Ok(Self(storage))
    }

    pub(crate) fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<CacheStorage>()
    }
}

impl CacheStorage {
    #[inline]
    pub(crate) fn keyed_outcome(
        &mut self,
        key: usize,
        evaluate: impl FnOnce() -> Option<ErrorCode>,
    ) -> Option<ErrorCode> {
        let slot = key % KEYED_CACHE_SLOTS;
        if self.keys[slot] != key {
            self.keys[slot] = key;
            self.outcomes[slot] = Some(evaluate());
        }
        self.outcomes[slot].flatten()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn keyed_cache_checks_collisions_and_resets_between_columns() {
        if DictionaryCache::RESERVED_BYTES == 0 {
            return;
        }
        let mut cache = DictionaryCache::try_new().unwrap();
        let storage = &mut cache.0[0];
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::LowerBound)),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(
            storage.keyed_outcome(0, || panic!("duplicate lookup")),
            Some(ErrorCode::LowerBound)
        );
        assert_eq!(storage.keyed_outcome(KEYED_CACHE_SLOTS, || None), None);
        assert_eq!(
            storage.keyed_outcome(0, || Some(ErrorCode::UpperBound)),
            Some(ErrorCode::UpperBound)
        );
        storage.keys.fill(usize::MAX);
        assert_eq!(storage.keyed_outcome(0, || None), None);
    }
}
