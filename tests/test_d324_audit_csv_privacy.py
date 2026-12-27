"""D-324: CSV التدقيق المصدَّر بلا اسم مصدر/مجلد/مزود/مستخدم/مضيف صريح.

عينة T-59 الحية: source_name وjob_dir صريحان 216/216 واسم مزود
صريح في cloud/permitted. التصدير حدّ المشاركة، فيُهشَّم/يُعمَّم كل
صف بما فيه القديم، مع بقاء العدّ والتمييز.
"""
import csv
import io
import json


def test_d324_export_hashes_source_dir_outputs_and_generic_providers(
        tmp_path, monkeypatch):
    from utils import audit

    monkeypatch.setattr(audit, "_current_user", lambda: "Admin")
    monkeypatch.setattr(audit, "_hostname", lambda: "LAPTOP-J9600CKH")
    rows = [
        {"user": "Admin", "host": "LAPTOP-J9600CKH",
         "source_name": "PowerSchool SIS training.mp4",
         "job_dir": r"C:\Users\Admin\Documents\PowerSchool SIS",
         "outputs": ["PowerSchool SIS.docx"],
         "cloud_providers": ["anthropic"],
         "permitted_providers": ["anthropic", "azure_openai"],
         "error": r"failed C:\Users\Admin\secret\file.mp4",
         "status": "completed", "text_left_device": True},
        {"user": "sha256:0123456789ab", "host": "sha256:0123456789ab",
         "source_name": "PowerSchool SIS training.mp4",
         "job_dir": r"C:\Users\Admin\Documents\PowerSchool SIS",
         "outputs": [], "cloud_providers": [],
         "permitted_providers": ["anthropic"],
         "status": "completed", "text_left_device": False},
    ]
    (tmp_path / "audit.jsonl").write_text(
        "\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    out = audit.export_csv(tmp_path)
    text = out.read_text(encoding="utf-8-sig")
    for leaked in ("Admin", "LAPTOP-J9600CKH", "PowerSchool", "SIS",
                   "anthropic", "azure_openai", r"C:\Users", "secret"):
        assert leaked not in text, text
    parsed = list(csv.DictReader(io.StringIO(text)))
    assert len(parsed) == 2
    for key in ("user", "host", "source_name", "job_dir"):
        assert parsed[0][key].startswith("sha256:"), (key, parsed[0])
    # نفس المصدر/المجلد = نفس البصمة: العدّ والتمييز باقيان بلا هوية.
    assert parsed[0]["source_name"] == parsed[1]["source_name"]
    assert parsed[0]["job_dir"] == parsed[1]["job_dir"]
    assert json.loads(parsed[0]["outputs"])[0].startswith("sha256:")
    assert json.loads(parsed[0]["cloud_providers"]) == ["مزود سحابي"]
    assert json.loads(parsed[0]["permitted_providers"]) == [
        "مزود سحابي", "مزود سحابي"]
    assert parsed[0]["status"] == "completed"
