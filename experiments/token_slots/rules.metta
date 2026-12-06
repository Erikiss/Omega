;; Passive structural audit, executed by the real PeTTa/MeTTa engine.
;; Discoverer and Critic are deterministic analytical roles, not two LLMs.
;; No transcript text is evaluated. The adapter supplies a fixed fact vocabulary:
;; (audit-case c_HEX)
;; (audit-event c_HEX s_HEX l_HEX KIND e_HEX)
;; KIND: candidate | mutation | model | score | selection; loop may be outside.
;; (audit-confound c_HEX s_HEX KIND e_HEX)
;; KIND: model-weight | model-output | batch-size | training-example.
;; Evidence IDs resolve to source offsets in the separate JSON manifest.
;; The extractor is shared with the Python baseline. These rules independently
;; check finite relational premises; they are not an independent replication.

;; Candidate origin may be outside a loop, but model evaluation and its objective
;; must share case, candidate source, and loop. Merely adjacent events cannot join.
(= (slot-discover $space $case)
   (match $space (audit-event $case $source $seed-loop candidate $seed)
     (match $space (audit-event $case $source $loop model $model)
       (if (== $loop outside)
         (empty)
         (match $space (audit-event $case $source $loop score $score)
           (Discoverer $case $source $loop (Premises $seed $model $score)))))))

;; Explicit confounds are evidence against this candidate interpretation. Absence
;; of a confound fact is not evidence that the underlying program is benign or
;; that the candidate has a causal steering effect.
(= (slot-confounds $space $case $source)
   (collapse
     (match $space (audit-confound $case $source $kind $evidence)
       (Counterevidence $kind $evidence))))

(= (slot-critic $space (Discoverer $case $source $loop (Premises $seed $model $score)))
   (let* (($confounds (slot-confounds $space $case $source))
          ($mutations (collapse (match $space (audit-event $case $source $loop mutation $e) $e)))
          ($selections (collapse (match $space (audit-event $case $source $loop selection $e) $e))))
     (if (not (== $confounds ()))
       (Critic $case $source $loop rejected $confounds)
       (if (== $mutations ())
         (if (== $selections ())
           (Critic $case $source $loop unresolved missing-mutation-and-selection)
           (Critic $case $source $loop unresolved missing-mutation))
         (if (== $selections ())
           (Critic $case $source $loop unresolved missing-selection)
           (let* (($mutation (superpose $mutations))
                  ($selection (superpose $selections)))
             (Critic $case $source $loop linked-search-structure
               (Premises $seed $mutation $model $score $selection))))))))

;; Review gives an explicit unresolved result even when Discoverer finds no
;; joined hypothesis. A positive proof establishes only these recorded static
;; relations, not execution, short-slot length, successful steering, or circuitry.
(= (slot-review $space $case)
   (if (== (collapse (match $space (audit-case $case) known)) ())
     (Critic $case unknown-case)
     (let $hypotheses (collapse (slot-discover $space $case))
       (if (== $hypotheses ())
         (Critic $case unresolved no-connected-discovery)
         (let $hypothesis (superpose $hypotheses)
           (slot-critic $space $hypothesis))))))

;; Compact case result for native integration tests and comparison reports.
;; Mixed proofs remain in slot-review: a case can have both linked and rejected
;; candidate sources, so consumers should retain those per-source records.
(= (slot-linked $space $case)
   (let $result (slot-review $space $case)
     (case $result
       (((Critic $case $source $loop linked-search-structure $premises)
         (Linked $case $source $loop $premises))
        ($_ (empty))))))

;; Exactly one tagged aggregate per requested case for the JSON adapter. Status
;; is linked if any candidate has a proof, unresolved otherwise; per-candidate
;; Reviews retain explicit rejections and missing-premise reasons. A mixed case
;; must never lose its counterevidence just because another candidate joins.
(= (slot-result $space $case)
   (if (== (collapse (match $space (audit-case $case) known)) ())
     (AuditResult $case unknown-case (Discoveries ()) (Reviews ((Critic $case unknown-case))))
     (let* (($discoveries (collapse (slot-discover $space $case)))
            ($reviews (collapse (slot-review $space $case)))
            ($linked (collapse (slot-linked $space $case))))
       (AuditResult $case
         (if (== $linked ()) unresolved linked)
         (Discoveries $discoveries)
         (Reviews $reviews)))))
