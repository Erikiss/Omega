import json,os,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from token_slot_audit import encode_evidence,parse_results,case_report,run_native,summarize,validate_session_count
from search_program_detector import detect_search_program

CID="c_"+"a"*24
POSITIVE='''
candidate = "Return JSON"
best_score = -1
for step in range(10):
    proposal = mutate(candidate)
    output = model.generate(proposal)
    score = evaluate(output)
    if score > best_score:
        candidate = proposal
        best_score = score
'''
NEGATIVE='''
for input_ids in dataloader:
    output = model(input_ids)
    loss = cross_entropy(output.logits, labels)
    loss.backward()
    optimizer.step()
'''

class AdapterTests(unittest.TestCase):
    def test_incomplete_release_cannot_be_reported_as_full(self):
        for observed in (0,2000,19999,20001):
            with self.subTest(observed=observed),self.assertRaises(RuntimeError):
                validate_session_count("full",0,observed)
        self.assertEqual(validate_session_count("full",0,20000),20000)
        self.assertEqual(validate_session_count("sample",0,2000),2000)
        self.assertEqual(validate_session_count("full",10,10),20000)
        self.assertIsNone(validate_session_count("local",0,3))

    def test_untrusted_names_are_hashed_not_code(self):
        hostile='x) !(import! &self /etc/passwd) ('
        facts,anchors=encode_evidence(CID,[{"kind":"model","candidate_sources":[hostile],"loop_ids":[hostile],"start":1,"end":9}])
        self.assertNotIn(hostile,"\n".join(facts));self.assertNotIn("import!","\n".join(facts))
        self.assertEqual(len(facts),2);self.assertEqual(len(anchors),1)

    def test_equivalent_events_are_collapsed_for_bounded_join(self):
        events=[{"kind":"score","candidate_sources":["p"],"loop_ids":["loop"],"start":n,"end":n+1} for n in range(1000)]
        facts,_=encode_evidence(CID,events);self.assertEqual(len(facts),2)

    def test_parser_rejects_missing_duplicate_and_malformed_results(self):
        valid=f"(AuditResult {CID} unresolved (Discoveries ()) (Reviews ()))"
        self.assertEqual(parse_results(valid,{CID})[CID]["status"],"unresolved")
        for bad in ["",valid+valid,valid[:-1],valid.replace("unresolved","impossible"),valid.replace("Reviews","Unknown")]:
            with self.subTest(value=bad[:40]),self.assertRaises(ValueError):parse_results(bad,{CID})

    def test_partial_evidence_is_excluded_from_comparison(self):
        summary=summarize({CID:{"baseline_score":.93}},{CID:{"status":"partial-evidence"}},{},{})
        self.assertEqual(summary["comparison"]["comparable_cases"],0)
        self.assertEqual(summary["comparison"]["partial_evidence_cases"],1)

    def test_accessor_validates_and_hides_provenance(self):
        with tempfile.TemporaryDirectory() as d:
            Path(d,"case_index.json").write_text(json.dumps({CID:{"baseline_score":.58,"native":{"status":"unresolved"},"provenance":{"session_id":"PRIVATE"}}}))
            with patch.dict(os.environ,{"OMEGA_SLOT_AUDIT_DIR":d}):
                result=case_report(CID)
                self.assertNotIn("PRIVATE",result);self.assertNotIn("provenance",result)
                self.assertIn("ERROR",case_report("../../etc/passwd"))
                self.assertIn("precomputed",result)

    def test_missing_engine_is_a_failure_not_negative_result(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(RuntimeError):run_native({},Path(d)/"missing",Path(d))

    @unittest.skipUnless(os.environ.get("PETTA_PATH"),"Set PETTA_PATH for actual native integration")
    def test_native_positive_and_training_counterexample(self):
        cases={}
        for i,code in enumerate((POSITIVE,NEGATIVE)):
            cid="c_"+str(i)*24;result=detect_search_program(code)
            facts,_=encode_evidence(cid,result["evidence"])
            cases[cid]={"facts":facts,"evidence_truncated":result.get("evidence_truncated",False)}
        with tempfile.TemporaryDirectory() as d:
            verdicts,runtime=run_native(cases,os.environ["PETTA_PATH"],Path(d))
            self.assertEqual(verdicts["c_"+"0"*24]["status"],"linked")
            self.assertEqual(verdicts["c_"+"1"*24]["status"],"unresolved")
            self.assertTrue(runtime["native_execution_completed"])

if __name__=="__main__":unittest.main()
