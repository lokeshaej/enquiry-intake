from enquiry_intake.documents.fallback import read_with_fallback


def _ok(text, conf=None):
    return lambda p: [(1, text, conf)]


def _boom(p):
    raise RuntimeError("boom")


def test_docling_first_when_it_works():
    eng, res, notes = read_with_fallback("x.pdf", False, _ok("docling text"), chain=[("b", _ok("other"))])
    assert eng == "docling" and res[0][1] == "docling text" and notes == []


def test_docling_error_falls_to_next_engine():
    eng, res, notes = read_with_fallback("x.pdf", False, _boom, chain=[("b", _ok("from b"))])
    assert eng == "b" and "docling: RuntimeError" in notes[0]


def test_docling_empty_falls_to_next_engine():
    eng, _, _ = read_with_fallback("x.pdf", False, _ok("   "), chain=[("b", _ok("from b"))])
    assert eng == "b"


def test_missing_library_is_skipped_not_a_crash():
    def missing(p): raise ImportError("no module")
    eng, _, notes = read_with_fallback("x.jpg", True, _boom, chain=[("a", missing), ("b", _ok("ok", 0.9))])
    assert eng == "b" and "a: not installed" in notes


def test_all_fail_raises_with_every_reason():
    try:
        read_with_fallback("x.pdf", False, _boom, chain=[("a", _boom), ("b", _ok(""))])
    except RuntimeError as e:
        assert "docling" in str(e) and "a:" in str(e) and "b: no text" in str(e)
    else:
        raise AssertionError("should raise")


def test_item_with_only_a_reference_is_dropped_when_other_items_have_specs():
    from enquiry_intake.stages.extract import drop_shell_items
    shell = {"customer_ref": [{"value": "R1"}], "bag_type_phrase": [{"value": "SOS bag"}]}
    real = {"width": [{"value": "260"}], "quantities": [{"value": "30,000"}]}
    rej = []
    assert drop_shell_items([shell, real], rej) == [real] and rej and rej[0]["field"] == "_item_without_specs"
    assert drop_shell_items([shell], []) == [shell]          # nothing real anywhere: keep it, the rules will ask the customer


def test_unit_declared_once_in_a_table_header_is_applied_but_never_guessed():
    from enquiry_intake.stages.extract import declared_unit
    assert declared_unit("| Item | W x G x L (mm) | GSM |") == "mm"
    assert declared_unit("Please note all dimensions in cm.") == "cm"
    assert declared_unit("W x G x L (mm) ... and also (cm)") is None        # two different units: ask, do not choose
    assert declared_unit("Size 220 x 300") is None                           # nothing declared: the rules ask


def test_handle_type_is_filled_from_the_bag_phrase_when_the_model_left_it_out():
    from enquiry_intake.stages.extract import repair_handle_type
    ph = {"value": "square bottom bags with flat handles", "quote": "square bottom bags with flat handles", "source": "mail body", "confidence": 0.9}
    it = {"bag_type_phrase": [ph]}
    repair_handle_type(it)
    assert it["handle_type"][0]["value"] == "flat" and it["handle_type"][0]["quote"] == "flat handles"
    it2 = {"bag_type_phrase": [{**ph, "value": "square bottom bag"}]}
    repair_handle_type(it2)
    assert "handle_type" not in it2                                   # no handle words, nothing invented
    it3 = {"handle_type": [{"value": "twisted"}], "bag_type_phrase": [ph]}
    repair_handle_type(it3)
    assert it3["handle_type"][0]["value"] == "twisted"                # the model's own value is never overwritten
