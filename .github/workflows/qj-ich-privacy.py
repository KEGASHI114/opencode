"""[QJ-ICH] Scan the tracked tree without disclosing matched data or private patterns."""
import os
import re
import subprocess
import sys

forbidden = re.compile(r"\.(pem|key|p12|pfx|jks|docx|doc|xlsx|xls|pptx|sqlite|sqlite3|db|db-wal|db-shm|basalt)$|(^|/)(ich-private/|api_key\.txt$|\.panel_token$|\.deny-regex$|hub\.db$|catalog\.db$)|(^|/)(panel|services/qj-ich-hub)/(keys|usage)\.json$", re.I)
paths = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
if any(forbidden.search(os.fsdecode(path)) for path in paths):
    sys.exit("Forbidden private document, database or key file in the tracked tree")

for label, pattern in [
    ("credentials", r"sk-basalt-[A-Za-z0-9_-]{8,}|sk-llm-[A-Za-z0-9_-]{8,}|-----BEGIN (RSA |EC |OPENSSH |DSA |ENCRYPTED )?PRIVATE KEY-----"),
    ("internal", os.environ.get("INTERNAL_DENY_REGEX")),
]:
    if not pattern:
        continue
    # Do not use -q or pipe to a consumer that could mask a read error.
    result = subprocess.run(["git", "grep", "-I", "-i", "-E", "--", pattern],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if result.returncode == 0:
        sys.exit(f"Sensitive content matched the {label} rule (redacted)")
    if result.returncode != 1:
        sys.exit(f"git grep failed for {label} (exit {result.returncode})")
