"""Stable read projections for durable session events.

The storage layer owns ordering and pagination; this module owns the public
event shape so every reader exposes the same contract without repeating JSON
decoding logic.
"""

import json


def event_view(row):
    """Convert a SQLite event row to the transport-neutral session shape."""
    return {
        'seq': row['seq'],
        'type': row['kind'],
        'data': json.loads(row['payload']),
        'created': row['created'],
    }


def event_views(rows):
    """Project an iterable of SQLite rows while preserving storage order."""
    return [event_view(row) for row in rows]
