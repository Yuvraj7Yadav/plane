# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Relation webhooks must report serializer-accepted, saved values."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from plane.api.serializers.issue import IssueSerializer
from plane.app.serializers.issue import IssueCreateSerializer
from plane.bgtasks.webhook_task import model_activity
from plane.db.models import Issue
from plane.utils.serializers import issue_relation_snapshot, writable_data

pytestmark = pytest.mark.unit


def dispatch(requested, current, saved):
    with patch("plane.bgtasks.webhook_task.webhook_activity.delay") as queued:
        model_activity(
            model_name="issue",
            model_id=str(uuid4()),
            requested_data=requested,
            current_instance=json.dumps(current),
            updated_instance=saved,
            actor_id=str(uuid4()),
            slug="workspace",
        )
        return queued


@pytest.mark.parametrize("field", ["state_id", "parent_id", "assignee_ids", "label_ids"])
def test_unknown_public_api_alias_does_not_dispatch(field):
    body = {field: str(uuid4())}
    serializer = IssueSerializer(data=body, partial=True)
    assert serializer.is_valid(), serializer.errors
    assert serializer.validated_data == {}
    accepted = writable_data(serializer, body)
    assert accepted == {}
    queued = dispatch(accepted, {field: str(uuid4())}, {})
    queued.assert_not_called()


def test_writable_data_excludes_read_only_fields_and_keeps_writable_fields():
    serializer = IssueSerializer(data={}, partial=True)
    assert writable_data(serializer, {"id": str(uuid4()), "name": "New title", "unknown": True}) == {
        "name": "New title"
    }


@pytest.mark.parametrize("field", ["state", "parent"])
@pytest.mark.parametrize("changes", [True, False])
@pytest.mark.parametrize("reverse_keys", [True, False])
def test_scalar_alias_conflicts_follow_saved_value(field, changes, reverse_keys):
    old, new = uuid4(), uuid4()
    value, alias_value = (new, old) if changes else (old, new)
    body = {field: str(value), f"{field}_id": str(alias_value)}
    if reverse_keys:
        body = dict(reversed(body.items()))
    instance = Issue(id=uuid4(), **{f"{field}_id": old})
    serializer = IssueCreateSerializer(instance, data=body, partial=True)
    related_model = serializer.fields[field].queryset.model
    with (
        patch.object(serializer.fields[field], "run_validation", return_value=related_model(id=value)),
        patch.object(serializer.fields[f"{field}_id"], "run_validation", return_value=related_model(id=alias_value)),
        patch.object(instance, "save"),
    ):
        saved = serializer.update(instance, serializer.to_internal_value(body))

    assert getattr(saved, f"{field}_id") == value
    accepted = writable_data(serializer, body)
    queued = dispatch(accepted, {f"{field}_id": str(old)}, issue_relation_snapshot(saved, accepted))
    if changes:
        queued.assert_called_once()
        assert queued.call_args.kwargs["field"] == field
        assert queued.call_args.kwargs["new_value"] == str(value)
    else:
        queued.assert_not_called()


@pytest.mark.parametrize("field", ["state", "parent"])
def test_clearing_scalar_relation_uses_saved_none(field):
    old = uuid4()
    issue = Issue(**{f"{field}_id": None})
    body = {f"{field}_id": str(old)}
    queued = dispatch(body, {f"{field}_id": str(old)}, issue_relation_snapshot(issue, body))
    queued.assert_called_once()
    assert queued.call_args.kwargs["new_value"] is None


@pytest.mark.parametrize("field,alias", [("assignees", "assignee_ids"), ("labels", "label_ids")])
@pytest.mark.parametrize("saved_members", [0, 1])
def test_list_webhook_uses_saved_members_not_requested_or_annotated_ids(field, alias, saved_members):
    old, requested, retained = uuid4(), uuid4(), uuid4()
    relation = MagicMock()
    persisted = [retained] if saved_members else []
    relation.values_list.return_value = persisted
    issue = SimpleNamespace(**{field: relation, alias: [old]})
    body = {alias: [str(requested), str(retained)]}
    queued = dispatch(body, {alias: [str(old)]}, issue_relation_snapshot(issue, body))
    queued.assert_called_once()
    assert queued.call_args.kwargs["new_value"] == [str(identifier) for identifier in persisted]
    relation.values_list.assert_called_once_with("pk", flat=True)


def test_snapshot_queries_only_accepted_relations_once():
    assignees = MagicMock()
    labels = MagicMock()
    assignees.values_list.return_value = []
    issue = SimpleNamespace(assignees=assignees, labels=labels)
    assert issue_relation_snapshot(issue, {"name": "title", "assignees": [], "assignee_ids": []}) == {"assignees": []}
    assignees.values_list.assert_called_once()
    labels.values_list.assert_not_called()


def test_public_api_state_change_is_preserved():
    old, new = uuid4(), uuid4()
    issue = Issue(state_id=new)
    body = {"state": str(new)}
    queued = dispatch(body, {"state": str(old)}, issue_relation_snapshot(issue, body))
    queued.assert_called_once()
