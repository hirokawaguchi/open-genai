import pytest

from app import store


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("TASKLOG_DB_PATH", str(tmp_path / "tasklog.db"))
    monkeypatch.setenv("INTERNAL_SIGNING_SECRET", "")
    monkeypatch.setattr(store, "DB_PATH", str(tmp_path / "tasklog.db"))
    store.init_db()
    return store


def access(user="member@example.jp", *, admin=False, team="team-1", members=None):
    people = members or [
        {"userId": "member@example.jp", "userName": "メンバー"},
        {"userId": "other@example.jp", "userName": "他の人"},
    ]
    return store.Access(
        user,
        "tenant-1",
        {
            team: {
                "teamId": team,
                "teamName": "市民課",
                "admin": admin,
                "member": True,
                "inherited": False,
                "members": people,
            }
        },
    )


def test_member_creates_issue_moves_board_and_comments(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    issue = db.create_issue(
        member,
        {
            "projectId": project["id"],
            "title": "窓口の案内",
            "body": "本文",
            "assignee": "other@example.jp",
        },
    )
    assert issue["issueKey"] == "TASK-1"
    assert issue["status"] == "open"
    assert issue["assignee"] == "other@example.jp"
    moved = db.update_issue(member, issue["id"], {"status": "doing"})
    assert moved["status"] == "doing"
    done = db.update_issue(member, issue["id"], {"status": "done"})
    assert done["status"] == "done"
    assert done["doneAt"]
    commented = db.add_comment(member, issue["id"], "確認しました")
    assert commented["comments"][0]["body"] == "確認しました"
    page = db.home(member, "team-1")
    assert page["generalProjects"][0]["key"] == "TASK"
    assert page["projects"] == []
    assert page["generalIssues"][0]["issueKey"] == "TASK-1"


def test_materialize_puts_the_issue_into_the_current_box(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    issue = db.create_issue(member, {"projectId": project["id"], "title": "窓口の案内"})
    made = db.materialize_work(member, issue["id"])
    assert made["issueKey"] == "TASK-1"
    assert len(made["works"]) == 1
    work = made["works"][0]
    assert work["title"] == "窓口の案内"
    assert work["size"] == 1
    assert work["timeboxStart"]
    again = db.materialize_work(member, issue["id"])
    assert len(again["works"]) == 1
    page = db.home(member, "team-1")
    placed = [item for item in page["boxes"]["current"]["issues"] if item["sourceIssueId"] == issue["id"]]
    assert len(placed) == 1
    assert placed[0]["sourceIssueKey"] == "TASK-1"
    assert placed[0]["sourceProjectName"] == "通常"
    assert page["generalIssues"][0]["works"][0]["id"] == work["id"]
    renamed = db.update_issue(member, issue["id"], {"title": "窓口の見直し"})
    assert renamed["title"] == "窓口の見直し"
    assert renamed["works"][0]["title"] == "窓口の見直し"
    placed = db.get_issue(member, work["id"])
    assert placed["title"] == "窓口の見直し"
    assert placed["completionText"] == "窓口の見直し"


def test_finishing_work_marks_the_issue_resolved(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    issue = db.create_issue(member, {"projectId": project["id"], "title": "窓口の案内"})
    made = db.materialize_work(member, issue["id"])
    work = db.get_issue(member, made["works"][0]["id"])
    finished = db.set_check(member, work["id"], work["checks"][0]["id"], True)
    assert finished["status"] == "done"
    source = db.get_issue(member, issue["id"])
    assert source["status"] == "resolved"
    reopened = db.set_check(member, work["id"], work["checks"][0]["id"], False)
    assert reopened["status"] == "doing"
    source = db.get_issue(member, issue["id"])
    assert source["status"] == "doing"


def test_reopening_work_leaves_a_closed_issue_closed(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    issue = db.create_issue(member, {"projectId": project["id"], "title": "窓口の案内"})
    made = db.materialize_work(member, issue["id"])
    work = db.get_issue(member, made["works"][0]["id"])
    db.set_check(member, work["id"], work["checks"][0]["id"], True)
    db.update_issue(member, issue["id"], {"status": "done"})
    db.set_check(member, work["id"], work["checks"][0]["id"], False)
    source = db.get_issue(member, issue["id"])
    assert source["status"] == "done"


def test_viewer_cannot_update_and_other_team_cannot_read(db):
    admin = access("admin@example.jp", admin=True)
    project = db.create_project(
        admin, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    db.add_member(admin, project["id"], "viewer@example.jp", "viewer")
    viewer = access("viewer@example.jp")
    with pytest.raises(store.TasklogError) as raised:
        db.create_issue(viewer, {"projectId": project["id"], "title": "見られない"})
    assert raised.value.status == 403
    issue = db.create_issue(admin, {"projectId": project["id"], "title": "課題"})
    with pytest.raises(store.TasklogError) as commented:
        db.add_comment(viewer, issue["id"], "だめ")
    assert commented.value.status == 403
    outsider = access("outsider@example.jp", team="team-2")
    with pytest.raises(store.TasklogError) as hidden:
        db.get_issue(outsider, issue["id"])
    assert hidden.value.status == 403


def test_assignee_must_be_a_team_member(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    with pytest.raises(store.TasklogError) as raised:
        db.create_issue(
            member,
            {"projectId": project["id"], "title": "担当", "assignee": "stranger@example.jp"},
        )
    assert raised.value.status == 400


def test_timebox_editor_still_cannot_complete(db):
    admin = access("chief@example.jp", admin=True)
    db.set_chief(admin, "team-1", "chief@example.jp")
    project = db.create_project(
        admin, {"teamId": "team-1", "key": "DX", "name": "更改", "mode": "plan"}
    )
    db.add_member(admin, project["id"], "editor@example.jp", "editor")
    editor = access("editor@example.jp", admin=False)
    issue = db.create_issue(
        admin,
        {
            "projectId": project["id"],
            "title": "議会",
            "timeboxStart": "2026-10-05",
            "completionText": "答弁案が記録にある",
            "completionMode": "chief",
            "priority": "high",
            "size": 1,
        },
    )
    with pytest.raises(store.TasklogError):
        db.update_issue(editor, issue["id"], {"status": "done"})


def test_general_issue_keeps_dates_and_resolved_status(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    keys = [status["key"] for status in project["statuses"]]
    assert keys == ["open", "doing", "resolved", "done"]
    issue = db.create_issue(
        member,
        {
            "projectId": project["id"],
            "title": "日程",
            "priority": "high",
            "startDate": "2026-12-01",
            "dueDate": "2026-12-12",
        },
    )
    assert issue["startDate"] == "2026-12-01"
    assert issue["dueDate"] == "2026-12-12"
    assert issue["priority"] == "high"
    moved = db.update_issue(member, issue["id"], {"startDate": "2026-12-03", "dueDate": "2026-12-18"})
    assert moved["startDate"] == "2026-12-03"
    assert moved["dueDate"] == "2026-12-18"


def test_wiki_pages_stay_inside_the_project(db):
    member = access()
    project = db.create_project(
        member, {"teamId": "team-1", "key": "TASK", "name": "通常", "cadence": "general"}
    )
    page = db.create_wiki(
        member, project["id"], {"title": "手順", "body": "最初の手順", "tags": "設計, 手順, 設計"}
    )
    assert page["tags"] == ["設計", "手順"]
    child = db.create_wiki(
        member, project["id"], {"title": "詳細", "body": "補足", "parentId": page["id"]}
    )
    updated = db.update_wiki(member, page["id"], {"body": "改訂した手順"})
    assert updated["body"] == "改訂した手順"
    titles = [item["title"] for item in db.list_wiki(member, project["id"])]
    assert titles == ["手順", "詳細"]
    db.delete_wiki(member, page["id"])
    assert db.list_wiki(member, project["id"]) == []
    assert child["parentId"] == page["id"]
    admin = access("admin@example.jp", admin=True)
    other = db.create_project(
        admin, {"teamId": "team-1", "key": "OTHER", "name": "別", "cadence": "general"}
    )
    db.add_member(admin, other["id"], "viewer@example.jp", "viewer")
    viewer = access("viewer@example.jp")
    with pytest.raises(store.TasklogError) as raised:
        db.create_wiki(viewer, other["id"], {"title": "書けない"})
    assert raised.value.status == 403
