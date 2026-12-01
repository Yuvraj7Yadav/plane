# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Issue update endpoints queue saved relation IDs, not ignored/raw input."""

from uuid import uuid4

import pytest

from plane.bgtasks.webhook_task import model_activity
from plane.db.models import Issue, Project, ProjectMember, State, User

pytestmark = [pytest.mark.contract, pytest.mark.django_db]


@pytest.fixture
def setup(workspace, create_user, mock_celery, settings):
    settings.WEB_URL = "http://localhost:3000"
    project = Project.objects.create(name="Webhooks", identifier="WH", workspace=workspace)
    ProjectMember.objects.create(project=project, workspace=workspace, member=create_user, role=20)
    old_state = State.objects.create(name="Todo", group="backlog", project=project)
    new_state = State.objects.create(name="Doing", group="started", project=project)
    issue = Issue.objects.create(name="Issue", project=project, workspace=workspace, state=old_state)
    parent = Issue.objects.create(name="Parent", project=project, workspace=workspace, state=old_state)
    mock_celery.reset_mock()
    return project, issue, parent, new_state


def activity_kwargs(mock_celery):
    calls = [call.kwargs for call in mock_celery.call_args_list if call.kwargs.get("model_name") == "issue"]
    assert len(calls) == 1
    return calls[0]


@pytest.mark.parametrize("public", [False, True])
def test_state_change_uses_saved_snapshot(public, workspace, setup, session_client, api_key_client, mock_celery):
    project, issue, _, state = setup
    prefix = "/api/v1" if public else "/api"
    client = api_key_client if public else session_client
    field = "state" if public else "state_id"
    url = f"{prefix}/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/"
    response = client.patch(url, {field: str(state.id)}, format="json")
    assert response.status_code == (200 if public else 204), response.data
    issue.refresh_from_db()
    kwargs = activity_kwargs(mock_celery)
    assert kwargs["updated_instance"] == {"state": str(issue.state_id)}
    mock_celery.reset_mock()
    model_activity(**kwargs)
    assert mock_celery.call_count == 1
    assert mock_celery.call_args.kwargs["new_value"] == str(state.id)


def test_public_api_ignores_unknown_relation_alias(workspace, setup, api_key_client, mock_celery):
    project, issue, _, state = setup
    old_state_id = issue.state_id
    url = f"/api/v1/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/"
    response = api_key_client.patch(url, {"state_id": str(state.id)}, format="json")
    assert response.status_code == 200, response.data
    issue.refresh_from_db()
    assert issue.state_id == old_state_id
    kwargs = activity_kwargs(mock_celery)
    assert kwargs["requested_data"] == {}
    mock_celery.reset_mock()
    model_activity(**kwargs)
    mock_celery.assert_not_called()


def test_internal_parent_conflict_reports_the_saved_parent(workspace, setup, session_client, mock_celery):
    project, issue, parent, _ = setup
    url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/"
    response = session_client.patch(url, {"parent": str(parent.id), "parent_id": None}, format="json")
    assert response.status_code == 204, response.data
    issue.refresh_from_db()
    assert issue.parent_id == parent.id
    kwargs = activity_kwargs(mock_celery)
    assert kwargs["updated_instance"] == {"parent": str(parent.id)}
    mock_celery.reset_mock()
    model_activity(**kwargs)
    assert mock_celery.call_count == 1
    assert mock_celery.call_args.kwargs["new_value"] == str(parent.id)


def test_internal_filtered_assignees_report_only_saved_members(
    workspace, setup, session_client, create_user, mock_celery
):
    project, issue, _, _ = setup
    unique = uuid4().hex
    outsider = User.objects.create(email=f"{unique}@plane.so", username=unique)
    url = f"/api/workspaces/{workspace.slug}/projects/{project.id}/issues/{issue.id}/"
    response = session_client.patch(url, {"assignee_ids": [str(create_user.id), str(outsider.id)]}, format="json")
    assert response.status_code == 204, response.data
    assert list(issue.assignees.values_list("id", flat=True)) == [create_user.id]
    kwargs = activity_kwargs(mock_celery)
    assert kwargs["updated_instance"] == {"assignees": [str(create_user.id)]}
    mock_celery.reset_mock()
    model_activity(**kwargs)
    assert mock_celery.call_args.kwargs["new_value"] == [str(create_user.id)]
