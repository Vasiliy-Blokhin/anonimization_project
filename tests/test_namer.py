from app.engine.keywords import KeywordSet
from app.engine.namer import NeutralNamer, split_segments

KW = KeywordSet.parse("customer, invoice, billing")


def test_split_segments_snake():
    assert split_segments("customer_name") == [("customer", 0, 8), ("name", 9, 13)]


def test_split_segments_camel():
    segs = split_segments("fetchCustomerInvoice")
    assert [s[0] for s in segs] == ["fetch", "Customer", "Invoice"]


def test_segment_mask_partial():
    n = NeutralNamer()
    assert n.segment_mask("customer_name", KW) is not None
    out = n.segment_mask("customer_name", KW)
    assert "customer" not in out.lower()
    assert out.endswith("_name")  # нетронутый хвост сохранён


def test_segment_mask_full_word():
    n = NeutralNamer()
    out = n.segment_mask("customers", KW)
    assert out is not None and "customer" not in out.lower()


def test_segment_mask_no_hit():
    n = NeutralNamer()
    assert n.segment_mask("unrelated_field", KW) is None


def test_consistency_across_calls():
    """Одинаковые исходники -> одинаковые замены (кросс-языковая связность)."""
    n1, n2 = NeutralNamer(), NeutralNamer()
    assert n1.segment_mask("getCustomerInvoice", KW) == n2.segment_mask("getCustomerInvoice", KW)


def test_memo_same_namer_stable():
    n = NeutralNamer()
    a = n.segment_mask("fetchCustomerInvoice", KW)
    b = n.segment_mask("fetchCustomerInvoice", KW)
    assert a == b
    c = n.segment_mask("CustomerModel", KW)
    assert c != a


def test_full_name_type_aware():
    n = NeutralNamer()
    assert n.full_name("customer_name", "column") == "fld_1_txt"
    assert n.full_name("invoice_date", "column") == "fld_2_ts"
    assert n.full_name("customer_id", "column") == "fld_3_id"
    # мемо: тот же объект -> то же имя
    assert n.full_name("CUSTOMER_NAME", "column") == "fld_1_txt"


def test_full_name_context_prefix():
    n = NeutralNamer()
    assert n.full_name("customers", "table").startswith("tbl_")
    assert n.full_name("billing", "schema").startswith("sch_")
    assert n.full_name("v_customer_summary", "view").startswith("vw_")


def test_full_name_uniqueness():
    n = NeutralNamer()
    names = {n.full_name(f"name_{i}", "table") for i in range(20)}
    assert len(names) == 20


def test_mask_text():
    n = NeutralNamer()
    out = n.mask_text("Заказчик customer подписал договор", KW)
    assert "customer" not in out.lower()
    assert "[MASK_" in out


def test_segment_mask_nested_fragment_keeps_rest():
    n = NeutralNamer()
    assert n.segment_mask("getcustomerdata", KW) == "getd1data"
    assert n.segment_mask("customers", KW) == "d2s"
    assert n.segment_mask("customername", KW) == "d3name"


def test_segment_mask_case_follows_identifier():
    n = NeutralNamer()
    assert n.segment_mask("customername", KW) == "d1name"
    assert n.segment_mask("CustomerName", KW) == "D1Name"  # тот же номер — свой регистр


def test_split_segments_cyrillic():
    assert [s[0] for s in split_segments("РеакторБлок")] == ["Реактор", "Блок"]
    assert [s[0] for s in split_segments("реакторБлоков")] == ["реактор", "Блоков"]
    assert [s[0] for s in split_segments("РЕАКТОР_БЛОК")] == ["РЕАКТОР", "БЛОК"]


def test_segment_mask_cyrillic():
    kw = KeywordSet.parse("реактор")
    n = NeutralNamer()
    assert n.segment_mask("РеакторБлок", kw) == "D1Блок"
    assert n.segment_mask("получить_реактор", kw) == "получить_d2"
    assert n.segment_mask("реакторногосостояние", kw) == "d3ногосостояние"
    assert n.segment_mask("блоков", kw) is None


def test_segment_mask_short_word_whole_segment_only():
    kw = KeywordSet.parse("id")
    n = NeutralNamer()
    assert n.segment_mask("customerId", kw) == "customerD1"
    assert n.segment_mask("customer_id", kw) == "customer_d2"  # другой идентификатор — свой номер
    assert n.segment_mask("identifier", kw) is None


def test_mask_text_nested_in_cyrillic_word():
    kw = KeywordSet.parse("заказчик")
    n = NeutralNamer()
    out = n.mask_text("Заказчик подписал договор с Заказчиком", kw)
    assert out == "[MASK_1] подписал договор с [MASK_1]ом"
    assert "аказчик" not in out


def test_full_name_cyrillic_type_suffix():
    n = NeutralNamer()
    assert n.full_name("имя_клиента", "column").endswith("_txt")
    assert n.full_name("дата_создания", "column").endswith("_ts")
    assert n.full_name("статус_блока", "column").endswith("_st")
