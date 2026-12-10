import unittest

from wave_app.diagnostics import redact_typed_values


class DiagnosticRedactionTests(unittest.TestCase):
    def test_redacts_text_from_workflow_and_task_plan_payloads(self):
        secret_value = "private@example.com"
        state = {
            "planned_actions": [{
                "operation": "type_text",
                "target": "Email",
                "text_value": secret_value,
                "value": secret_value,
            }],
            "current_action": {
                "operation": "type_text",
                "target": "Email",
                "text_value": secret_value,
            },
            "current_plan": {
                "steps": [{
                    "operation": "type_text",
                    "target_label": "Email",
                    "text_value": secret_value,
                }],
            },
        }

        redacted = redact_typed_values(state)
        self.assertNotIn(secret_value, str(redacted))
        self.assertTrue(redacted["planned_actions"][0]["text_value_redacted"])
        self.assertNotIn("text_value", redacted["planned_actions"][0])
        self.assertTrue(redacted["current_plan"]["steps"][0]["text_value_redacted"])

    def test_does_not_change_the_in_memory_source_object(self):
        state = {
            "operation": "type_text",
            "target": "Email",
            "text_value": "private@example.com",
        }

        redacted = redact_typed_values(state)
        self.assertEqual(state["text_value"], "private@example.com")
        self.assertNotIn("text_value", redacted)
        self.assertTrue(redacted["text_value_redacted"])

    def test_redacts_question_from_pharmarag_ask_skill(self):
        question = "Private clinical case details"
        state = {
            "original_instruction": f"Ask PharmaRAG: {question}",
            "actions": [{
                "operation": "pharmarag_skill",
                "skill": "ask",
                "arguments": {"question": question},
            }],
            "current_plan": {
                "steps": [{
                    "operation": "pharmarag_skill",
                    "skill": "ask",
                    "arguments": {"question": question},
                }],
            },
        }
        redacted = redact_typed_values(state)
        self.assertNotIn(question, str(redacted))
        self.assertEqual(redacted["original_instruction"], "[redacted PharmaRAG query content]")
        self.assertTrue(redacted["actions"][0]["arguments"]["question_redacted"])
        self.assertTrue(redacted["current_plan"]["steps"][0]["arguments"]["question_redacted"])
        self.assertEqual(state["actions"][0]["arguments"]["question"], question)

    def test_leaves_non_typing_action_payloads_unchanged(self):
        state = {
            "operation": "select_control",
            "target": "Continue",
            "text_value": "not a typed value",
        }
        self.assertEqual(redact_typed_values(state), state)


if __name__ == "__main__":
    unittest.main()
