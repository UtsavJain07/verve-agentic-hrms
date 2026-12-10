"""The synthetic demo company: a deterministic generator and the code that stores it.

`company.plan_company()` lays out the people, departments and offices in memory from a seed and
an anchor date; `store.seed_database()` writes that plan. The same seed and anchor always give
byte-identical data. Every person is fictional: names come from a seeded generator, emails use
`example.com`, and phone numbers use a range no Indian mobile number starts with.
"""
