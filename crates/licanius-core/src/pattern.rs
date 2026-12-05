//! Boolean Thompson search with a checked, caller-owned arena.
use regex_automata::{
    nfa::thompson::{NFA, State, WhichCaptures},
    util::{primitives::StateID, syntax},
};
use std::mem::size_of;

use crate::CoreError;

pub const PATTERN_INPUT_BYTES: usize = 64 * 1024;
const NFA_BYTES: usize = 1024 * 1024;
// The builder's intermediate states can be larger than the finished NFA's.
// Bound the intermediate separately and check the finished matcher.
const NFA_BUILD_BYTES: usize = 4 * NFA_BYTES;

#[derive(Debug, Clone)]
pub(crate) struct Pattern {
    source: String,
    full: bool,
    nfa: NFA,
}

impl PartialEq for Pattern {
    fn eq(&self, other: &Self) -> bool {
        self.full == other.full && self.source == other.source
    }
}

impl Pattern {
    pub(crate) fn compile(source: String, full: bool) -> Result<Self, String> {
        let nfa = NFA::compiler()
            .configure(
                NFA::config()
                    .which_captures(WhichCaptures::None)
                    .nfa_size_limit(Some(NFA_BUILD_BYTES)),
            )
            .syntax(syntax::Config::new().nest_limit(64))
            .build(&source)
            .map_err(|_| "invalid, unsupported or oversized regular expression".to_owned())?;
        if nfa.memory_usage() > NFA_BYTES {
            return Err("compiled regular expression exceeds its size limit".into());
        }
        Ok(Self { source, full, nfa })
    }

    pub(crate) fn retained_bytes(&self) -> usize {
        self.source.capacity() + self.nfa.memory_usage()
    }

    pub(crate) fn states(&self) -> usize {
        self.nfa.states().len()
    }

    pub(crate) fn matches(
        &self,
        text: &str,
        scratch: &mut PatternScratch,
    ) -> Result<bool, CoreError> {
        let bytes = text.as_bytes();
        let n = self.states();
        let scratch = scratch.0.get_mut(..n * 4).ok_or(CoreError::InvalidOption(
            "regex scratch is too small for the compiled pattern",
        ))?;
        let (arena, rest) = scratch.split_at_mut(n * 2);
        let (mut current, mut next) = (StateSet::new(arena), StateSet::new(rest));
        next.clear();
        current.clear();
        for at in 0..=bytes.len() {
            if at == 0 || (!self.full && text.is_char_boundary(at)) {
                current.insert(self.nfa.start_anchored());
            }
            let mut cursor = 0;
            // The queue also visits the epsilon closure at this byte position.
            // Each state is inserted once, including in an epsilon cycle.
            while cursor < current.len {
                let id = current.ids[cursor];
                cursor += 1;
                let consuming = match &self.nfa.states()[id.as_usize()] {
                    State::ByteRange { trans } => trans.matches(bytes, at).then_some(trans.next),
                    State::Sparse(trans) => trans.matches(bytes, at),
                    State::Dense(trans) => trans.matches(bytes, at),
                    State::Look { look, next } => {
                        if self.nfa.look_matcher().matches(*look, bytes, at) {
                            current.insert(*next);
                        }
                        None
                    }
                    State::Union { alternates } => {
                        for &alternative in alternates {
                            current.insert(alternative);
                        }
                        None
                    }
                    State::BinaryUnion { alt1, alt2 } => {
                        current.insert(*alt1);
                        current.insert(*alt2);
                        None
                    }
                    State::Capture { next, .. } => {
                        current.insert(*next);
                        None
                    }
                    State::Match { .. } if !self.full || at == bytes.len() => return Ok(true),
                    State::Fail | State::Match { .. } => None,
                };
                if let Some(id) = consuming {
                    next.insert(id);
                }
            }
            if self.full && next.len == 0 {
                break;
            }
            current.clear();
            std::mem::swap(&mut current, &mut next);
        }
        Ok(false)
    }
}

struct StateSet<'a> {
    ids: &'a mut [StateID],
    seen: &'a mut [StateID],
    len: usize,
}

impl<'a> StateSet<'a> {
    fn new(arena: &'a mut [StateID]) -> Self {
        let (ids, seen) = arena.split_at_mut(arena.len() / 2);
        Self { ids, seen, len: 0 }
    }

    fn clear(&mut self) {
        self.seen.fill(StateID::ZERO);
        self.len = 0;
    }

    fn insert(&mut self, id: StateID) {
        let slot = &mut self.seen[id.as_usize()];
        if *slot == StateID::ZERO {
            *slot = StateID::MAX;
            self.ids[self.len] = id;
            self.len += 1;
        }
    }
}

#[derive(Debug, Default)]
pub struct PatternScratch(Vec<StateID>);

impl PatternScratch {
    pub fn required_bytes(states: usize) -> Option<usize> {
        states.checked_mul(4 * size_of::<StateID>())
    }

    pub fn try_new(states: usize) -> Result<Self, CoreError> {
        let slots = states.checked_mul(4).ok_or(CoreError::WorkspaceOverflow)?;
        let mut arena = Vec::new();
        arena
            .try_reserve_exact(slots)
            .map_err(|_| CoreError::Reservation("could not reserve regex search states"))?;
        arena.resize(slots, StateID::ZERO);
        Ok(Self(arena))
    }

    pub fn bytes(&self) -> usize {
        self.0.capacity() * size_of::<StateID>()
    }
}
