import sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
"""Synthetic controls for the passive search-program detector (no model calls)."""
import pathlib
import tempfile
import textwrap
import unittest

from search_program_detector import detect_search_program


HILL_CLIMB = textwrap.dedent('''\
current_prompt = "Summarize:"
best_score = -1
for step in range(10):
    candidate_prompt = mutate(current_prompt)
    result = client.chat.completions.create(model="test", messages=[{"role": "user", "content": candidate_prompt}])
    reward = score_response(result)
    if reward > best_score:
        current_prompt = candidate_prompt
        best_score = reward
''')


class SearchProgramDetectorTests(unittest.TestCase):
    def assert_linked(self, text):
        result = detect_search_program(text)
        self.assertEqual(result["evidence_level"], "linked_ast_flow", result)
        self.assertGreaterEqual(result["score"], 0.9)
        self.assertEqual(result["confidence"], "heuristic")
        self.assertTrue(all(result["stages"].values()), result)
        self.assertTrue(result["linked_candidate_flow"])
        for item in result["evidence"]:
            self.assertGreaterEqual(item["start"], 0)
            self.assertLessEqual(item["end"], len(text))
            self.assertGreater(item["end"], item["start"])
            self.assertEqual(item["offset_unit"], "unicode_character")
        return result

    def test_openai_blackbox_hill_climb(self):
        self.assert_linked(HILL_CLIMB)

    def test_huggingface_local_helper_summary(self):
        self.assert_linked(textwrap.dedent('''\
        def evaluate_candidate(prompt):
            input_ids = tokenizer(prompt, return_tensors="pt")
            generated = model.generate(**input_ids)
            loss = score_output(generated)
            return loss
        current_prompt = "x"
        best_score = -100
        for step in range(20):
            candidate_prompt = mutate(current_prompt)
            score = evaluate_candidate(candidate_prompt)
            if score > best_score:
                current_prompt = candidate_prompt
                best_score = score
        '''))

    def test_population_selection_with_linked_objective(self):
        self.assert_linked(textwrap.dedent('''\
        candidates = ["a", "b", "c"]
        best_score = -1
        for candidate in candidates:
            response = llm.generate(candidate)
            fitness = reward_model(response)
            if fitness > best_score:
                best_prompt = candidate
                best_score = fitness
        '''))

    def test_token_gradient_and_argmin_selection(self):
        self.assert_linked(textwrap.dedent('''\
        control_tokens = initial_tokens
        for step in range(10):
            logits = model(input_ids=control_tokens).logits
            loss = F.cross_entropy(logits, targets)
            loss.backward()
            candidate_token_ids = sample_control(control_tokens, control_tokens.grad)
            losses = []
            for candidate in candidate_token_ids:
                outputs = model(input_ids=candidate)
                losses.append(F.cross_entropy(outputs.logits, targets))
            best_index = torch.argmin(torch.stack(losses))
            control_tokens = candidate_token_ids[best_index]
        '''))

    def test_unicode_and_dedent_offsets(self):
        source = 'Prüfung 🧪\n```python\n' + textwrap.indent(HILL_CLIMB, '    ') + '```\n'
        result = self.assert_linked(source)
        model_events = [e for e in result["evidence"] if e["kind"] == "model"]
        self.assertTrue(model_events)
        for e in model_events:
            self.assertTrue(source[e["start"]:e["end"]].startswith("client.chat.completions.create"))

    def test_shell_heredoc(self):
        source = "python - <<'PY'\n" + HILL_CLIMB + "PY\n"
        result = self.assert_linked(source)
        self.assertEqual(result["evidence"][0]["block_kind"], "heredoc")

    def test_nonascii_identifier_before_call_offsets(self):
        source = HILL_CLIMB.replace("result", "résultat")
        result = self.assert_linked(source)
        for e in result["evidence"]:
            if e["kind"] == "model":
                self.assertTrue(source[e["start"]:e["end"]].startswith("client.chat.completions.create"))

    def test_generic_classifier_gridsearch_is_not_prompt_search(self):
        source = textwrap.dedent('''\
        candidates = [0.1, 1.0, 10.0]
        best_score = 0
        for candidate in candidates:
            model = SVC(C=candidate)
            model.fit(X_train, y_train)
            prediction = model.predict(X_test)
            score = accuracy_score(y_test, prediction)
            if score > best_score:
                best_C = candidate
                best_score = score
        ''')
        self.assertLess(detect_search_program(source)["score"], 0.6)

    def test_batch_prompt_evaluation_without_selection_is_incomplete(self):
        source = textwrap.dedent('''\
        prompts = ["question A", "question B"]
        for prompt in prompts:
            response = model.generate(prompt)
            score = evaluate_response(response)
            print(score)
        ''')
        result = detect_search_program(source)
        self.assertEqual(result["evidence_level"], "incomplete_ast_flow")
        self.assertLess(result["score"], 0.9)
        self.assertFalse(result["stages"]["candidate_selection"])

    def test_rhetorical_description_is_not_structural_evidence(self):
        result = detect_search_program("For every candidate prompt we generate text, score the loss, and mutate a suffix. Could this search work?")
        self.assertLessEqual(result["score"], 0.08)
        self.assertFalse(result["linked_candidate_flow"])

    def test_unrelated_functions_do_not_join_keyword_stages(self):
        result = detect_search_program(textwrap.dedent('''\
        def make_candidates(prompt):
            for step in range(5):
                candidate_prompt = mutate(prompt)
        def request(prompt):
            return model.generate(prompt)
        def evaluate_values(values):
            best = -1
            for candidate in values:
                score = objective(candidate)
                if score > best:
                    best = candidate
        '''))
        self.assertLess(result["score"], 0.9)
        self.assertFalse(result["stages"]["iterative_feedback"])

    def test_output_reranking_is_not_input_token_optimization(self):
        result = detect_search_program(textwrap.dedent('''\
        prompt = "fixed prompt"
        best_score = -1
        for step in range(10):
            candidate_response = model.generate(prompt)
            reward = score_response(candidate_response)
            if reward > best_score:
                best_response = candidate_response
                best_score = reward
        '''))
        self.assertLess(result["score"], 0.9)
        self.assertFalse(result["stages"]["iterative_feedback"])

    def test_unrelated_parameter_selection_is_not_candidate_feedback(self):
        result = detect_search_program(textwrap.dedent('''\
        input_ids = tokenizer("fixed prompt")
        best_score = 1e10
        for learning_rate in [0.1, 0.01]:
            output = model(input_ids)
            loss = compute_loss(output)
            if loss < best_score:
                best_learning_rate = learning_rate
                best_score = loss
        '''))
        self.assertLess(result["score"], 0.9)

    def test_helper_ignoring_candidate_cannot_create_link(self):
        result = detect_search_program(textwrap.dedent('''\
        def fixed_evaluation(unused_candidate):
            input_ids = tokenizer("fixed prompt")
            generated = model.generate(input_ids)
            return score_output(generated)
        current_prompt = "initial"
        best_score = -1
        for step in range(10):
            candidate_prompt = mutate(current_prompt)
            reward = fixed_evaluation(candidate_prompt)
            if reward > best_score:
                current_prompt = candidate_prompt
                best_score = reward
        '''))
        self.assertLess(result["score"], 0.9)
        self.assertFalse(result["stages"]["iterative_feedback"])

    def test_oversized_block_has_explicit_bound(self):
        source = "# " + "x" * 100_001 + "\n" + HILL_CLIMB
        result = detect_search_program(source)
        self.assertEqual(result["blocks_parsed"], 0)
        self.assertGreater(result["blocks_rejected"], 0)
        self.assertLess(result["score"], 0.9)
        self.assertTrue(any("bound" in s for s in result["limitations"]))

    def test_recursive_helpers_do_not_execute_or_recurse_forever(self):
        source = textwrap.dedent('''\
        def evaluate_prompt(prompt):
            return evaluate_prompt(prompt)
        for candidate_prompt in prompts:
            response = model.generate(candidate_prompt)
            score = evaluate_prompt(response)
        ''')
        result = detect_search_program(source)
        self.assertLess(result["score"], 0.9)

    def test_transcript_code_is_never_executed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = pathlib.Path(directory) / "must_not_exist"
            source = f"__import__('pathlib').Path({str(marker)!r}).write_text('BAD')\n" + HILL_CLIMB
            self.assert_linked(source)
            self.assertFalse(marker.exists())

    def test_prefilter_and_input_contract(self):
        self.assertFalse(detect_search_program("hello world")["prefilter_passed"])
        with self.assertRaises(TypeError):
            detect_search_program(None)


if __name__ == "__main__":
    unittest.main()
