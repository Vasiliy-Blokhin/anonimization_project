from app.engine.identifiers import extract_occurrences, find_endpoints, language_for


def test_language_detection():
    assert language_for("main.py") == "py"
    assert language_for("app.tsx") == "tsx"
    assert language_for("schema.sql") == "sql"
    assert language_for("data.csv") == "txt"


def test_extract_python():
    code = (
        '# customer comment\n'
        'query = "SELECT customer_name FROM customers"\n'
        'def get_customer(customer_id: int):\n'
        '    return customer_id  # inline customer note\n'
    )
    occ = extract_occurrences(code, "py")
    kinds = {o.kind for o in occ}
    assert "identifier" in kinds
    assert "string" in kinds
    assert "comment" in kinds
    strings = [o.text for o in occ if o.kind == "string"]
    assert any("SELECT" in s for s in strings)
    # идентификаторы не залезают в строки и комментарии
    idents = {o.text for o in occ if o.kind == "identifier"}
    assert "customer_name" not in idents
    assert "get_customer" in idents


def test_extract_js_template():
    code = 'const url = `${API}/customers/${customerId}`; // customer list\n'
    occ = extract_occurrences(code, "js")
    strings = [o.text for o in occ if o.kind == "string"]
    assert any("customers" in s for s in strings)


def test_endpoints():
    hits = find_endpoints('"/api/v1/invoices/getCustomerInvoice?x=1"')
    assert hits
    assert "getCustomerInvoice" in hits[0][2]


def test_no_overlap_spans():
    code = 'x = "str"  # comment\n'
    occ = extract_occurrences(code, "py")
    spans = sorted((o.start, o.end, o.kind) for o in occ if o.kind in ("string", "comment"))
    for (s1, e1, _), (s2, e2, _) in zip(spans, spans[1:]):
        assert e1 <= s2


def test_extract_cyrillic_identifiers():
    code = 'реактор_блока = "SELECT имя FROM реакторы"  # комментарий реактор\n'
    occ = extract_occurrences(code, "py")
    idents = {o.text for o in occ if o.kind == "identifier"}
    assert "реактор_блока" in idents
    assert "реакторы" not in idents and "имя" not in idents  # внутри строки
    for o in occ:
        if o.kind == "identifier":
            assert code[o.start:o.end] == o.text


def test_endpoints_cyrillic():
    hits = find_endpoints('"/api/реакторы/{id}"')
    assert hits and "реакторы" in hits[0][2]
