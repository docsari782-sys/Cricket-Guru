"""Regression tests for explicit internal-only AI routing."""
import unittest

from app import ai_gateway


class AIWebSearchRoutingTests(unittest.TestCase):
    def test_explicit_internal_only_instruction_bypasses_web_search(self):
        message = (
            "Do not use online search or Google Search grounding. Use only internal backend tools "
            "to prepare the Cricket Guru AI Test Match proposal. Scheduled time: 2026-12-10T19:00:00+06:00. "
            "Do not save or publish."
        )
        self.assertTrue(ai_gateway._explicitly_disables_web_search(message))
        self.assertFalse(ai_gateway._is_web_search_request(message))

    def test_bengali_internal_only_instruction_bypasses_web_search(self):
        message = "ম্যাচের কাজটি শুধু ব্যাকএন্ড টুল দিয়ে করো, অনলাইন সার্চ করবে না।"
        self.assertTrue(ai_gateway._explicitly_disables_web_search(message))
        self.assertFalse(ai_gateway._is_web_search_request(message))

    def test_exact_admin_prompt_with_bengali_use_word_bypasses_web_search(self):
        message = (
            "অনলাইন সার্চ ব্যবহার করবে না। আমাদের Backend-এর অভ্যন্তরীণ Match Tools ব্যবহার করে "
            "বর্তমানে থাকা ম্যাচগুলোর তালিকা দেখাও। কোনো ম্যাচ পরিবর্তন করবে না।"
        )
        self.assertTrue(ai_gateway._explicitly_disables_web_search(message))
        self.assertFalse(ai_gateway._is_web_search_request(message))

    def test_cricket_fixture_discovery_uses_internal_source_route(self):
        prompts = (
            "আজকের ক্রিকেট ম্যাচের ফিক্সচার খুঁজে দাও",
            "Find upcoming cricket fixtures",
            "বাংলাদেশের পরের ম্যাচ খুঁজে দাও",
            "ক্রিকেট ম্যাচ যোগ করার জন্য তথ্য খুঁজে বের করো",
        )
        for prompt in prompts:
            with self.subTest(prompt=prompt):
                self.assertTrue(ai_gateway._is_cricket_fixture_discovery_request(prompt))
    
    def test_non_cricket_and_live_score_analysis_are_not_fixture_discovery(self):
        self.assertFalse(ai_gateway._is_cricket_fixture_discovery_request("আজকের ফুটবল ম্যাচের স্কোর দেখাও"))
        self.assertFalse(ai_gateway._is_cricket_fixture_discovery_request("বাংলাদেশ ক্রিকেট দলের ইতিহাস বলো"))

    def test_fixture_reply_discloses_read_only_and_missing_timezone(self):
        reply = ai_gateway._fixture_discovery_reply({
            "fixtures": [{
                "title": "Bangladesh vs South Africa", "status": "upcoming",
                "scheduled_at": None, "venue": "",
            }],
            "cross_source": {
                "secondary_candidates": 2, "corroborated_candidates": 1,
            },
        })
        self.assertIn("সময়/টাইমজোন নিশ্চিত নয়", reply)
        self.assertIn("read-only", reply)
        self.assertIn("ম্যাচ ডেটাবেসে যোগ বা পরিবর্তন করা হয়নি", reply)

    def test_normal_live_score_question_still_uses_web_research(self):
        self.assertTrue(ai_gateway._is_web_search_request("আজকের ক্রিকেট ম্যাচের লাইভ স্কোর দেখাও"))

    def test_explicit_search_request_still_uses_web_research(self):
        self.assertTrue(ai_gateway._is_web_search_request("বাংলাদেশের পরের ম্যাচ অনলাইনে খুঁজে দাও"))


if __name__ == "__main__":
    unittest.main()
