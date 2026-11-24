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


def test_nested_fragment_inside_longer_word():
    kw = KeywordSet.parse("customer")
    assert kw.find_hits("customers") == [(0, 8)]
    assert kw.find_hits("getcustomerdata") == [(3, 11)]
    assert kw.find_hits("customer-name customer_x") == [(0, 8), (14, 22)]


def test_longest_term_wins():
    kw = KeywordSet.parse("react, reactor, reactor core")
    assert kw.find_hits("reactor core") == [(0, 12)]
    assert kw.find_hits("reactorcore") == [(0, 11)]
    assert kw.find_hits("react") == [(0, 5)]


def test_several_hits_in_one_word():
    kw = KeywordSet.parse("customer, invoice")
    assert kw.find_hits("customerinvoicetotal") == [(0, 8), (8, 15)]


def test_short_word_only_whole():
    kw = KeywordSet.parse("id")
    assert kw.find_hits("id, x_id, id2") == [(0, 2), (6, 8)]  # «id2» — не целое слово


def test_cyrillic_case_insensitive_and_nested():
    kw = KeywordSet.parse("Реактор")
    assert kw.find_hits("РЕАКТОР реакторного") == [(0, 7), (8, 15)]
    assert kw.find_hits("заказчик") == []
    assert kw.match_substring("РеакторногоОтдела") == "реактор"


def test_inner_separators_are_interchangeable():
    kw = KeywordSet.parse("acme-corp")
    assert kw.phrases == ["acme corp"] and kw.words == []
    assert kw.find_hits("AcmeCorp acme_corp acme-corp") == [(0, 8), (9, 18), (19, 28)]
    assert kw.find_hits("acme") == []


def test_phrase_with_short_part_needs_separator():
    kw = KeywordSet.parse("customer id")
    assert kw.find_hits("customer_id customer id") == [(0, 11), (12, 23)]
    assert kw.find_hits("приостановить") == []  # склейка коротких частей не ищется
