"""Regression tests for parsing the first AI investigation response."""
import unittest

from main import parse_initial_analysis


class InitialAnalysisParsingTests(unittest.TestCase):
    def test_full_sentence_description_and_one_concept_are_accepted(self):
        response = """{
          "status": "ready",
          "object_name": "Bicycle",
          "visible_observations": "A bicycle with two wheels and hand-operated brakes.",
          "uncertainty_note": "The precise brake design is not visible.",
          "concepts": [{
            "name": "Friction",
            "explanation": "Friction between the brake pads and wheel rim or rotor helps slow the bicycle.",
            "connection": "The braking surfaces press together and oppose the wheel's rotation."
          }],
          "opening_question": "What do you think changes when the rider squeezes the brake lever more firmly?"
        }"""
        result = parse_initial_analysis(
            response,
            "I am curious about how the brakes on my bicycle slow it down.",
            image_present=False,
        )
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.object_name, "Bicycle")
        self.assertEqual(len(result.concepts), 1)

    def test_photo_without_text_gets_safe_fallbacks(self):
        response = """{
          "status": "ready", "object_name": "Desk fan",
          "visible_observations": "A fan with a circular grille and blades.",
          "uncertainty_note": "The motor is not visible.",
          "concepts": [{"name": "Rotation", "explanation": "The blades rotate around an axis.", "connection": "Their rotation moves air through the room."}],
          "opening_question": "How might the blade speed affect the airflow?"
        }"""
        result = parse_initial_analysis(response, "", image_present=True)
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.object_name, "Desk fan")
        self.assertEqual(len(result.concepts), 1)

    def test_uncertain_result_becomes_a_clarification_not_a_server_failure(self):
        response = """{
          "status": "ready", "object_name": "Object in your photo",
          "visible_observations": "The image is too unclear to identify the object.",
          "uncertainty_note": "The object cannot be distinguished.",
          "concepts": [], "opening_question": "Could you upload a clearer photo?"
        }"""
        result = parse_initial_analysis(response, "", image_present=True)
        self.assertEqual(result.status, "uncertain")
        self.assertEqual(result.concepts, [])
        self.assertTrue(result.opening_question)

    def test_markdown_json_fence_is_tolerated(self):
        response = """```json
        {"status":"ready","object_name":"Ball","visible_observations":"A ball.",
        "uncertainty_note":"","concepts":[{"name":"Motion","explanation":"A ball can move.","connection":"It changes position as it moves."}],
        "opening_question":"What changes its motion?"}
        ```"""
        result = parse_initial_analysis(response, "A ball bouncing", image_present=False)
        self.assertEqual(result.status, "ready")
        self.assertEqual(result.object_name, "Ball")


if __name__ == "__main__":
    unittest.main()
