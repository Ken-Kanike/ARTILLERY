"""Rule-based deploy log diagnosis, used when no AI model is available."""

from __future__ import annotations

import re
from typing import Any

# pattern, cause, fix, confidence, safe to roll back automatically, next actions
_RULES: list[tuple[str, str, str, float, bool, list[str]]] = [
    (r"address already in use|EADDRINUSE",
     "The port the service listens on is already taken by another process.",
     "Stop the old process first, or give the new version a different port.",
     0.92, True, ["Check the previous version shut down", "Confirm the port in the service config"]),
    (r"(?:environment variable|env var|KeyError:)\s*'?([A-Z][A-Z0-9_]{2,})",
     "A required environment variable is missing: {0}.",
     "Add {0} to the deployment configuration, then deploy again.",
     0.9, True, ["Set {0} in every environment", "Check config at build time"]),
    (r"OOMKilled|out of memory|exit code 137|heap out of memory",
     "The container ran out of memory and was killed.",
     "Raise the memory limit, or load less data at startup.",
     0.88, True, ["Compare memory use with the last good release", "Look for large in-memory caches"]),
    (r"NotNullViolation|contains null values|migration failed|UndefinedColumn|relation .* does not exist",
     "A database migration failed on existing data.",
     "Add the column as nullable, fill in old rows, then make it required.",
     0.86, True, ["Test the migration on a copy of real data", "Split it into safe steps"]),
    (r"ModuleNotFoundError|Cannot find module|ImportError|ClassNotFoundException",
     "The release is missing a code dependency.",
     "Add the missing package to the dependency file and rebuild the image.",
     0.85, True, ["Rebuild from a clean cache", "Start the image once in CI"]),
    (r"ImagePullBackOff|manifest unknown|pull access denied",
     "The container image could not be pulled.",
     "Check the image tag exists and the cluster can read the registry.",
     0.85, True, ["Confirm the image was pushed", "Check registry credentials"]),
    (r"permission denied|EACCES|AccessDenied|\b403\b",
     "The service was refused access to something it needs.",
     "Grant the missing permission to the service's role or user.",
     0.7, False, ["Find which resource was refused", "Compare the role with the last good release"]),
    (r"connection refused|ECONNREFUSED|timed? ?out|ETIMEDOUT|no such host",
     "The service could not reach something it depends on.",
     "Check that the dependency is running and reachable from the new release.",
     0.6, False, ["Check the dependency's health", "Check network rules and host names"]),
]


def diagnose(log: str) -> dict[str, Any]:
    for pattern, cause, fix, confidence, auto_fixable, actions in _RULES:
        match = re.search(pattern, log, re.I)
        if match:
            groups = match.groups() or ("",)
            return {
                "root_cause": cause.format(*groups),
                "remediation": fix.format(*groups),
                "confidence": confidence,
                "auto_fixable": auto_fixable,
                "severity": "high",
                "action_items": [a.format(*groups) for a in actions],
                "engine": "rules",
            }
    return {
        "root_cause": "No known failure pattern found in this log.",
        "remediation": "Read the log around the first error line.",
        "confidence": 0.2, "auto_fixable": False, "severity": "unknown",
        "action_items": ["Find the first error, not the last", "Compare with the last good deploy"],
        "engine": "rules",
    }
