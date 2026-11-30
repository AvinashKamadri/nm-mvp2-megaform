import copy

import pytest

from foundation import forms

WRITTEN = {288: "Written answers to the questions",
           273: "An essay of up to 4,900 characters",
           275: "An essay of up to 2,000 characters"}

# uid -> (label limit, backend max_chars, required on the written path)
ANSWERS = {
    288: {"fddcc3f4d151a": (1250, 3000, True), "fbbdf6e72d032": (1500, 3000, True),
          "fe56a65c875fe": (1500, 3000, True), "f1af6c6588855": (1500, 6000, False)},
    273: {"fc9e8364a069b": (4900, 9000, True), "fb7a5515c86e5": (1150, 3000, True),
          "f3806097d2ee0": (1500, 6000, False)},
    275: {"f9e019e3b8a80": (100, 100, True), "fd91c87ed7c30": (2000, 4000, True),
          "fbe23beb537f4": (2500, 5000, True), "f515bc4eb4fa6": (1500, 6000, False)},
}
RADIO = {288: "f4970ed2d1327", 273: "fb920b294ea0c", 275: "f398caa8cde73"}


@pytest.mark.parametrize("form_id", forms.PILOT_FORM_IDS)
def test_written_choice(form_id):
    f = forms.load_form(form_id)
    assert f.written_choice == (RADIO[form_id], WRITTEN[form_id])
    assert WRITTEN[form_id] in f.field(RADIO[form_id]).options
    assert "video" in f.video_choice[1].lower()
    radio = f.field(RADIO[form_id])
    assert radio.type == "radio" and radio.required and radio.path == "choice"


@pytest.mark.parametrize("form_id", forms.PILOT_FORM_IDS)
def test_answer_fields_limits_and_flags(form_id):
    f = forms.load_form(form_id)
    got = {a.uid: (a.limit, a.max_chars, a.required) for a in f.answer_fields()}
    assert got == ANSWERS[form_id]
    assert [a.uid for a in f.answer_fields()] == list(ANSWERS[form_id])  # sequence order
    for a in f.answer_fields():
        assert a.type in ("text", "textarea") and a.path in ("written", "always")
        assert a.optional == a.label.startswith("Optional")
        assert a.limit <= a.max_chars
    optional = [a for a in f.answer_fields() if a.optional]
    assert len(optional) == 1 and not optional[0].required


@pytest.mark.parametrize("form_id", forms.PILOT_FORM_IDS)
def test_video_and_info_fields_are_excluded(form_id):
    f = forms.load_form(form_id)
    answer = {a.uid for a in f.answer_fields()}
    for fld in f.fields:
        if fld.path == "video" or fld.type == "info" or fld.uid == RADIO[form_id]:
            assert fld.uid not in answer
            if fld.path == "video":
                assert not fld.required
    assert any(fld.path == "video" for fld in f.fields)


def test_form_metadata():
    f = forms.load_form(288)
    assert f.id == 288 and f.name == "1 - Organization Form"
    assert f.version == "2026-10-06T10:44:29.825102-04:00"
    assert [x.sequence for x in f.fields] == sorted(x.sequence for x in f.fields)
    assert f.field("fddcc3f4d151a").group_uid == "f9008191c60a1"
    with pytest.raises(KeyError):
        f.field("nope")
    with pytest.raises(KeyError):
        forms.load_form(999)


def test_label_cleaning_and_limit_parsing():
    raw = forms.raw_form(288)
    raw["dynamic_fields"][4]["label"] = "2. Describe the nominee�s history   (up to 1,250 characters):"
    f = forms.form_from_json(raw)
    fld = f.field("fddcc3f4d151a")
    assert fld.label == "2. Describe the nominee's history (up to 1,250 characters):"
    assert "�" not in fld.label and fld.limit == 1250
    assert forms.label_limit("essay of up to 4,900 characters, place it") == 4900
    assert forms.label_limit("(up to 2,500 characters)") == 2500
    assert forms.label_limit("state the date") is None


def test_limit_falls_back_to_max_chars():
    f = forms.load_form(275)
    release = f.field("f9e019e3b8a80")  # "state the date..." has no character limit in its label
    assert release.limit == release.max_chars == 100


def test_drift_none_for_identical_and_renumbered_copy():
    live = forms.raw_form(273)
    live["id"], live["edition"], live["updated_at"] = 17, 4, "2026-11-24T00:00:00Z"
    assert forms.drift(273, live) == []


def test_drift_reports_changes():
    live = copy.deepcopy(forms.raw_form(288))
    live["dynamic_fields"][4]["label"] = "Something else"
    live["dynamic_fields"][5]["max_chars"] = 1000
    removed = live["dynamic_fields"].pop(7)
    live["dynamic_fields"].append({"uid": "fnew", "type": "text", "label": "New question", "sequence": 9})
    live["field_groups"][1]["visible_when"]["value"] = ["Written"]
    d = forms.drift(288, live)
    assert "field fddcc3f4d151a: label differs" in d
    assert any(x.startswith("field fbbdf6e72d032: max_chars") for x in d)
    assert f"field {removed['uid']}: missing on the live form" in d
    assert any(x.startswith("field fnew: only on the live form") for x in d)
    assert "group f9008191c60a1: visible_when differs" in d
