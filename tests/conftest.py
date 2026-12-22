"""Apply test defaults before any test module imports Keepstack."""
import os
import tempfile

_test_data = tempfile.TemporaryDirectory(prefix="keepstack-test-")
os.environ["KEEPSTACK_DATA_DIR"] = _test_data.name
os.environ["KEEPSTACK_AI_ENABLED"] = "false"
