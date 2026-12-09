"""Снимок схемы Lead Finder без реальных контактов и сетевых вызовов."""
from collections import Counter
from datetime import date
from hashlib import sha256
import json
import sqlite3
import unittest

from scripts.lead_finder_catalog_push import (
    REVIEW_DESCRIPTION,
    accumulated_batches,
    payload,
)


class LeadFinderBridgeTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        for sql in (
            "CREATE TABLE leads (id integer primary key, facts text, status text, touches integer, "
            "found_at text, last_touch text, draft text, note text)",
            "CREATE TABLE stop_list (mark text primary key, added_on text)",
            "CREATE TABLE lead_marks (mark text primary key, lead_id integer)",
        ):
            self.db.execute(sql)

    def add(self, ident, *, status="новый", touches=0, **changes):
        facts = {
            "owner_id": ident, "name": f"Тестовый мастер {ident}", "city": "Томск",
            "post_url": f"https://vk.com/wall-999_{ident}", "post_date": "2026-12-01",
            "phone": "+00000000000", "first_name": "Закрытое обращение",
            "niches": ["волосы"],
        } | changes
        self.db.execute("INSERT INTO leads (facts,status,touches,found_at,last_touch,draft,note) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (json.dumps(facts), status, touches, "2026-11-01",
                         "2026-11-02" if touches else None, "секретный черновик", "секретная заметка"))

    def batches(self, stats=None):
        self.db.execute("PRAGMA query_only=ON")
        return list(accumulated_batches(self.db, hash_salt="fixture-only", today=date(2026, 12, 9),
                                        stats=Counter() if stats is None else stats))

    def test_touched_first_and_batches_of_50(self):
        for i in range(1, 106):
            self.add(i, status="молчит" if i >= 104 else "новый", touches=1 if i >= 104 else 0)
        batches = self.batches()
        self.assertEqual(list(map(len, batches)), [50, 50, 5])
        self.assertEqual([x["vk_id"] for x in batches[0][:3]], [104, 105, 1])
        self.assertEqual([x["lead_finder_touched"] for x in batches[0][:3]], [True, True, False])
        self.assertTrue(all(c["lead_finder_review"] for batch in batches for c in batch))

    def test_refused_deleted_stopped_duplicated_and_no_vk_are_excluded(self):
        self.add(1, status="отказ", touches=1)
        self.add(2, status="удалить", touches=2)
        self.add(3)
        self.add(4)
        self.add(5, owner_id=0)
        self.add(6, post_url="https://vk.com.evil.example/wall-999_6")
        self.add(7)
        self.add(7, status="написали", touches=1)
        self.add(1, status="новый")
        self.add(8, status="написали", touches=0)
        self.add(9, name="Тестовый колорист")
        self.add(10, niches=["маникюр"])
        self.add(11, city="не найден в справочнике")
        self.add(12)
        self.db.execute("UPDATE leads SET found_at='2025-01-01' WHERE id = 14")
        stopped_vk = sha256(b"fixture-only:vk.com/id3").hexdigest()
        self.db.executemany("INSERT INTO stop_list VALUES (?, '2026-12-01')", [(stopped_vk,), ("second-mark",)])
        self.db.execute("INSERT INTO lead_marks VALUES ('second-mark', 4)")
        stats = Counter()
        [batch] = self.batches(stats)
        self.assertEqual([x["vk_id"] for x in batch], [7, 9, 10])
        self.assertEqual([x["category"] for x in batch], ["unclassified", "okrashivanie", "manikur"])
        self.assertEqual(stats["дубль"], 1)
        self.assertEqual(stats["нет VK"], 1)
        self.assertEqual(stats["истёк срок хранения"], 1)
        self.assertEqual(stats["отказ или стоп-лист"], 3)
        self.assertTrue(all(x["description"] == REVIEW_DESCRIPTION for x in batch))
        serialized = json.dumps(batch, ensure_ascii=False)
        for private in ("+00000000000", "Закрытое обращение", "секретный", "first_name", "phone"):
            self.assertNotIn(private, serialized)

    def test_post_date_is_tied_to_original_and_fallback_uses_its_own_date(self):
        self.add(1, post_url="https://m.vk.com/wall-2_8?from=feed",
                 post_date="2026-12-03", last_work_url="https://vk.com/wall1_70", last_work="2026-12-04")
        self.add(2, post_url="", post_date="2026-12-03",
                 last_work_url="https://vk.com/wall2_80", last_work="2026-12-04")
        [batch] = self.batches()
        cards = {card["vk_id"]: card for card in batch}
        self.assertEqual((cards[1]["source_post"], cards[1]["announced_on"]), ("wall-2_8", "2026-12-03"))
        self.assertEqual((cards[2]["source_post"], cards[2]["announced_on"]), ("wall2_80", "2026-12-04"))

    def test_manual_selection_still_works_and_requires_explicit_data(self):
        self.add(1)
        [card] = payload(self.db, [{"id": 1, "category": "strizhki", "description": "Свой текст оператора."}])
        self.assertEqual(card["description"], "Свой текст оператора.")
        self.assertNotIn("lead_finder_review", card)
        self.assertNotIn("phone", card)


if __name__ == "__main__":
    unittest.main()
