# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.


def writable_data(serializer, data):
    """Return only writable fields declared on the bound ``serializer``.

    Read-only fields are ignored on save, so callers use this to keep them out of
    activity and webhook payloads too.
    """
    return {
        key: value for key, value in data.items() if key in serializer.fields and not serializer.fields[key].read_only
    }


def issue_relation_snapshot(issue, data):
    """Capture saved relation IDs while handling an issue update.

    Only read relations included in the accepted request. In particular, do not
    use annotated assignee/label IDs or the original input: the serializer may
    have filtered those IDs while saving.
    """
    aliases = {"state_id": "state", "parent_id": "parent", "assignee_ids": "assignees", "label_ids": "labels"}
    snapshot = {}
    for key in data:
        field = aliases.get(key, key)
        if field in snapshot:
            continue
        if field in ("assignees", "labels"):
            snapshot[field] = [str(identifier) for identifier in getattr(issue, field).values_list("pk", flat=True)]
        elif field in ("state", "parent"):
            identifier = getattr(issue, f"{field}_id")
            snapshot[field] = str(identifier) if identifier is not None else None
    return snapshot
