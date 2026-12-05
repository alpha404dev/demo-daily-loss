import os

from hypothesis import settings

# Fixed seed everywhere (see @seed in the tests). "thorough" is the budget used for the evidence report.
settings.register_profile("default", max_examples=300, deadline=None)
settings.register_profile("thorough", max_examples=5000, deadline=None)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "default"))
