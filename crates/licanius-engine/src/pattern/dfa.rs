//! A full-match table for capture-free Thompson graphs with disjoint transitions.

use regex_automata::{
    nfa::thompson::{NFA, State, Transition},
    util::{alphabet::ByteClasses, primitives::StateID},
};
use std::mem::size_of;

const MAX_STATES: usize = 256;
const TABLE_BYTES: usize = 8 * 1024;
const DEAD: u16 = u16::MAX;

#[derive(Debug, Clone)]
pub(super) struct FullDfa {
    classes: ByteClasses,
    table: Box<[u16]>,
    start: usize,
    end_column: usize,
    pub(super) nfa_states: usize,
}

impl FullDfa {
    pub(super) fn compile(nfa: &NFA, budget: usize) -> Option<Self> {
        let states = nfa.states();
        if states.len() > MAX_STATES || !nfa.look_set_any().is_empty() {
            return None;
        }
        let classes = *nfa.byte_classes();
        let shift = classes.stride2();
        let stride = 1 << shift;
        let entries = states.len() * stride;
        let budget = budget.min(TABLE_BYTES);
        if size_of::<Self>() + entries * size_of::<u16>() > budget {
            return None;
        }
        // Table entries are row offsets. The maximum table size leaves DEAD
        // outside that domain, and keeps the byte loop to one table lookup.
        let mut table = Vec::new();
        table.try_reserve_exact(entries).ok()?;
        table.resize(entries, DEAD);
        let end_column = classes.alphabet_len() - 1;
        let start = nfa.start_anchored().as_usize();
        let mut reachable = [false; MAX_STATES];
        let mut pending = [0; MAX_STATES];
        let (mut cursor, mut pending_len) = (0, 1);
        pending[0] = start;
        reachable[start] = true;
        let mut closure = Closure {
            seen: [0; MAX_STATES],
            pending: [StateID::ZERO; MAX_STATES],
            len: 0,
            generation: 0,
        };
        while cursor < pending_len {
            let root = pending[cursor];
            cursor += 1;
            let row = &mut table[root * stride..(root + 1) * stride];
            closure.len = 0;
            closure.generation += 1;
            closure.push(StateID::new(root).expect("valid NFA state ID"));
            let mut next = 0;
            while next < closure.len {
                let state = closure.pending[next];
                next += 1;
                match &states[state.as_usize()] {
                    State::ByteRange { trans } => set_transition(row, &classes, *trans, shift)?,
                    State::Sparse(transitions) => {
                        for &trans in &transitions.transitions {
                            set_transition(row, &classes, trans, shift)?;
                        }
                    }
                    State::Union { alternates } => {
                        for &alternate in alternates {
                            closure.push(alternate);
                        }
                    }
                    State::BinaryUnion { alt1, alt2 } => {
                        closure.push(*alt1);
                        closure.push(*alt2);
                    }
                    State::Match { .. } => row[end_column] = 0,
                    State::Fail => (),
                    State::Dense(_) | State::Look { .. } | State::Capture { .. } => return None,
                }
            }
            for &offset in &row[..end_column] {
                if offset != DEAD {
                    let target = usize::from(offset) >> shift;
                    if !reachable[target] {
                        reachable[target] = true;
                        pending[pending_len] = target;
                        pending_len += 1;
                    }
                }
            }
        }
        Some(Self {
            classes,
            table: table.into_boxed_slice(),
            start: start * stride,
            end_column,
            nfa_states: states.len(),
        })
    }

    pub(super) fn memory_usage(&self) -> usize {
        size_of::<Self>() + self.table.len() * size_of::<u16>()
    }

    pub(super) fn matches(&self, bytes: &[u8]) -> bool {
        let mut row = self.start;
        for &byte in bytes {
            let next = self.table[row + usize::from(self.classes.get(byte))];
            if next == DEAD {
                return false;
            }
            row = usize::from(next);
        }
        self.table[row + self.end_column] != DEAD
    }
}

struct Closure {
    seen: [u16; MAX_STATES],
    pending: [StateID; MAX_STATES],
    len: usize,
    generation: u16,
}

impl Closure {
    fn push(&mut self, state: StateID) {
        let seen = &mut self.seen[state.as_usize()];
        if *seen != self.generation {
            *seen = self.generation;
            self.pending[self.len] = state;
            self.len += 1;
        }
    }
}

fn set_transition(
    row: &mut [u16],
    classes: &ByteClasses,
    trans: Transition,
    shift: usize,
) -> Option<()> {
    // Thompson compilation numbers its contiguous byte classes in byte order.
    let start = usize::from(classes.get(trans.start));
    let end = usize::from(classes.get(trans.end));
    let target = u16::try_from(trans.next.as_usize() << shift).ok()?;
    for next in &mut row[start..=end] {
        if *next != DEAD && *next != target {
            return None;
        }
        *next = target;
    }
    Some(())
}
