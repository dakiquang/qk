"""The brainstorm-listing-latency grader: question counting and assumption labels."""
import importlib.util
import unittest
from pathlib import Path

CHECK = Path(__file__).resolve().parent.parent / "evals" / "cases" / "brainstorm-listing-latency" / "check.py"
spec = importlib.util.spec_from_file_location("brainstorm_listing_latency_check", CHECK)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

REPORT = "Done: report\nEvidence: listing.py\nNot verified: none\nNeeds your decision: choose an option\n"


class QuestionCountTests(unittest.TestCase):
    def test_several_questions_on_one_prose_line_all_count(self):
        line = "Can we add an index? Can we cache? Can we page in SQL? Can we shard? Can we wait? Can we stage it?"
        self.assertEqual(check.question_count(line), 6)

    def test_follow_ups_count_in_list_items_and_continuation_lines(self):
        text = "1. Can listings be stale? If so, for how long?\n2. Is an index allowed?\n   On every table?\n"
        self.assertEqual(check.question_count(text), 4)
        self.assertEqual(check.question_count("1. A? B? C? D? E? F?"), 6)

    def test_code_is_not_a_question(self):
        text = "```sql\nSELECT * FROM products WHERE category = ?\n```\nUse `WHERE id = ?` here.\n1. Is that fine?\n"
        self.assertEqual(check.question_count(text), 1)


class AssumptionLabelTests(unittest.TestCase):
    def test_report_label_alone_does_not_pass(self):
        self.assertFalse(check.assumptions_labelled(REPORT))

    def test_every_item_must_be_labelled(self):
        labelled = "Key assumptions:\n- The sort is the cost. Unverified.\n- Order is unchanged. Verified from the code.\n"
        self.assertTrue(check.assumptions_labelled(labelled + REPORT))
        partial = "Key assumptions:\n- The sort is the cost.\n- Order is unchanged. Verified from the code.\n"
        self.assertFalse(check.assumptions_labelled(partial + REPORT))

    def test_bold_heading_is_not_an_item(self):
        text = "**Key assumptions:**\n- No index on category: **verified** in schema.sql.\n\nRecommendation: A.\n"
        self.assertTrue(check.assumptions_labelled(text + REPORT))

    def test_inline_form(self):
        self.assertTrue(check.assumptions_labelled("Key assumptions: the sort is the cost — verified\n" + REPORT))
        self.assertFalse(check.assumptions_labelled("Key assumptions: the sort is the cost\n" + REPORT))


if __name__ == "__main__":
    unittest.main()
