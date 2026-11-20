from app.engine.keywords import KeywordSet


def test_parse_single_words():
    kw = KeywordSet.parse("customer, invoice,  Billing ")
    assert set(kw.words) == {"customer", "invoice", "billing"}
    assert kw.phrases == []


def test_parse_multiline_and_dedup():
    kw = KeywordSet.parse("customer\nivan petrov\nCustomer, ivan  petrov")
    assert "customer" in kw.words
    assert kw.phrases == ["ivan petrov"]


def test_phrases_sorted_longest_first():
    kw = KeywordSet.parse("customer, customer invoice")
    assert kw.phrases == ["customer invoice"]
    assert "customer" in kw.words


def test_match_substring_case_insensitive():
    kw = KeywordSet.parse("Customer")
    assert kw.match_substring("getCUSTOMERData") == "customer"
    assert kw.match_substring("nothing here") is None


def test_match_segment_exact_and_substring():
    kw = KeywordSet.parse("customer, invoice")
    assert kw.match_segment("customers")      # подстрока (>= 3 символов)
    assert kw.match_segment("invoice")
    assert not kw.match_segment("counter")    # не содержит ключевое слово целиком... 


def test_short_word_not_substring():
    kw = KeywordSet.parse("id")
    assert kw.match_segment("id")          # точное совпадение
    assert not kw.match_segment("identifier")


def test_empty():
    assert not KeywordSet.parse("  , \n")
    assert not KeywordSet.parse([])
