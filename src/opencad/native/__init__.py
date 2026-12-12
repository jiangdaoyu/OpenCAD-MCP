"""Fixed-endpoint bridge client. Importing this package does not import pywin32."""

from .protocol import capabilities, read_artifact, request

__all__ = ["capabilities", "read_artifact", "request"]
