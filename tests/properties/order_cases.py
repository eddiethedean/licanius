from itertools import pairwise

from hypothesis import strategies as st

ORDERS = st.lists(
    st.fixed_dictionaries(
        {
            "lines": st.none()
            | st.lists(
                st.none()
                | st.fixed_dictionaries(
                    {
                        "qty.ordered": st.integers(0, 3),
                        "shipped": st.none() | st.integers(0, 4),
                        "price": st.integers(-2, 3),
                    }
                ),
                max_size=5,
            ),
        }
    ),
    max_size=12,
)

TWO_FAILURES = [
    {"lines": None},
    {"lines": [None, {"qty.ordered": 1, "shipped": 2, "price": -1}]},
]


def caps(data, count):
    cap = data.draw(
        st.sampled_from((0, 1, 100, max(0, count - 1), count, count + 1)), label="cap"
    )
    return dict.fromkeys((cap, count + 1))


def partition(batch, cuts):
    bounds = [0, *sorted(cuts), batch.num_rows]
    return [batch.slice(a, b - a) for a, b in pairwise(bounds)]
