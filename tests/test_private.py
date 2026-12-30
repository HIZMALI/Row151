import json
from contextlib import closing
import pytest

from row151.personal import Instructor, ReviewNeeded


class Mutable:
    def __init__(self, data):
        self.data = data

    def read(self):
        return json.dumps(self.data).encode()


def test_memory_across_instances_and_packs(tmp_path, data):
    src = Mutable(data)
    cli = Instructor(tmp_path, src)
    cli.audit("repeat")
    cli.approve("repeat")
    cli.approve("repeat")
    data.update(student_ids=[58,89], submissions=[[277,89,71], [19,58,50]])
    fresh = Instructor(tmp_path, src)
    test = fresh.audit("repeat")
    assert test.recalled and test.tried == 1 and test.action.params == (278,58,50)
    assert not fresh.audit("roster").recalled
    with closing(fresh.connect()) as db:
        db.execute("UPDATE rules SET kind='new_student', precondition='unused next student ID, no submissions'")
        db.commit()
    changed = fresh.audit("repeat")
    assert not changed.recalled and changed.action.kind == "same_score"
    data["submissions"] = []
    assert fresh.audit("repeat").action is None
    with pytest.raises(ReviewNeeded):
        fresh.approve("repeat")


def test_approval_and_repeat_export(tmp_path, data):
    cli = Instructor(tmp_path, Mutable(data))
    with pytest.raises(ReviewNeeded):
        cli.approve("roster")
    cli.audit("roster")
    with pytest.raises(ReviewNeeded):
        cli.export("roster")
    cli.approve("roster")
    cli.export("roster")
    cli.export("roster")
    files = list((tmp_path/"Proofs").glob("*.md"))
    assert len(files) == 1 and "INSERT INTO students (id) VALUES (151)" in files[0].read_text(encoding="utf8")
    files[0].write_bytes(b"other")
    with pytest.raises(ReviewNeeded):
        cli.export("roster")
    assert files[0].read_bytes() == b"other"


def test_source_changed_after_audit_and_after_approval(tmp_path, data):
    cli = Instructor(tmp_path, Mutable(data))
    cli.audit("cutoff")
    data["submissions"][0][2] = 53
    with pytest.raises(ReviewNeeded):
        cli.approve("cutoff")
    cli.audit("cutoff")
    cli.approve("cutoff")
    data["submissions"][0][2] = 54
    with pytest.raises(ReviewNeeded):
        cli.export("cutoff")
    assert not (tmp_path/"Proofs").exists()
