import os

from hypothesis import settings

settings.register_profile(
    "pr",
    max_examples=30,
    stateful_step_count=12,
    derandomize=True,
    database=None,
    deadline=None,
    print_blob=True,
)
settings.register_profile(
    "deep",
    max_examples=300,
    stateful_step_count=40,
    derandomize=False,
    database=None,
    deadline=None,
    print_blob=True,
)
settings.register_profile(
    "local",
    max_examples=100,
    stateful_step_count=25,
    derandomize=False,
    deadline=None,
    print_blob=True,
)
settings.load_profile(os.environ.get("LICANIUS_PROPERTY_PROFILE", "pr"))
