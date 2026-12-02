from agent.schema import MAX_FIELDS, default_schema

EXPECTED = [
    "sku",
    "product_name",
    "category",
    "store_id",
    "store_name",
    "date",
    "qty",
    "gross_amount",
    "net_amount",
    "unit_cost",
    "promo_flag",
    "return_flag",
]


def test_schema_loads_with_expected_fields():
    s = default_schema()
    assert s.field_names == EXPECTED
    assert len(s.fields) <= MAX_FIELDS


def test_required_fields_cover_primary_key():
    s = default_schema()
    assert set(s.dataset.primary_key) <= set(s.required_fields)


def test_every_field_has_bilingual_synonyms():
    for name, f in default_schema().fields.items():
        assert f.synonyms.en and f.synonyms.tr, name


def test_synonyms_do_not_collide_across_fields():
    seen: dict[str, str] = {}
    for name, f in default_schema().fields.items():
        for syn in f.synonyms.all():
            assert syn not in seen, f"{syn!r} listed under {seen.get(syn)} and {name}"
            seen[syn] = name
