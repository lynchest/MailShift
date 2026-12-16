import os
import tempfile

# Set before any mailshift import: paths.py resolves the data directory at import
# time, so without this the test suite writes into the real user data directory.
os.environ["MAILSHIFT_DATA_DIR"] = tempfile.mkdtemp(prefix="mailshift-tests-")
