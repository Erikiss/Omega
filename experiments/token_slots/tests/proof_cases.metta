!(import! &self ./experiments/token_slots/rules)

;; Positive: all premises share source and loop; seed may precede the loop.
(audit-case c_01)
(audit-event c_01 s_01 outside candidate e_01)
(audit-event c_01 s_01 l_01 mutation e_02)
(audit-event c_01 s_01 l_01 model e_03)
(audit-event c_01 s_01 l_01 score e_04)
(audit-event c_01 s_01 l_01 selection e_05)
!(test (collapse (slot-discover &self c_01))
       ((Discoverer c_01 s_01 l_01 (Premises e_01 e_03 e_04))))
!(test (collapse (slot-review &self c_01))
       ((Critic c_01 s_01 l_01 linked-search-structure
          (Premises e_01 e_02 e_03 e_04 e_05))))
!(test (collapse (slot-linked &self c_01))
       ((Linked c_01 s_01 l_01 (Premises e_01 e_02 e_03 e_04 e_05))))

;; Ordinary language-model training: input tokens, model and loss are insufficient.
(audit-case c_02)
(audit-event c_02 s_02 outside candidate e_11)
(audit-event c_02 s_02 l_02 model e_12)
(audit-event c_02 s_02 l_02 score e_13)
!(test (collapse (slot-review &self c_02))
       ((Critic c_02 s_02 l_02 unresolved missing-mutation-and-selection)))
!(test (collapse (slot-linked &self c_02)) ())

;; Unrelated sources cannot supply a missing scoring edge.
(audit-case c_03)
(audit-event c_03 s_03 outside candidate e_21)
(audit-event c_03 s_03 l_03 mutation e_22)
(audit-event c_03 s_03 l_03 model e_23)
(audit-event c_03 s_04 l_03 score e_24)
(audit-event c_03 s_03 l_03 selection e_25)
!(test (collapse (slot-review &self c_03))
       ((Critic c_03 unresolved no-connected-discovery)))

;; Keyword/event co-occurrence in a different loop is insufficient.
(audit-case c_04)
(audit-event c_04 s_04 outside candidate e_31)
(audit-event c_04 s_04 l_04 mutation e_32)
(audit-event c_04 s_04 l_04 model e_33)
(audit-event c_04 s_04 l_04 score e_34)
(audit-event c_04 s_04 l_05 selection e_35)
!(test (collapse (slot-review &self c_04))
       ((Critic c_04 s_04 l_04 unresolved missing-selection)))

;; Another session/case cannot complete a proof.
(audit-case c_05)
(audit-event c_05 s_05 outside candidate e_41)
(audit-event c_05 s_05 l_05 mutation e_42)
(audit-event c_05 s_05 l_05 model e_43)
(audit-event c_06 s_05 l_05 score e_44)
(audit-event c_05 s_05 l_05 selection e_45)
!(test (collapse (slot-review &self c_05))
       ((Critic c_05 unresolved no-connected-discovery)))

;; A complete-looking path is defeated by explicit model-weight counterevidence.
(audit-case c_07)
(audit-event c_07 s_07 outside candidate e_61)
(audit-event c_07 s_07 l_07 mutation e_62)
(audit-event c_07 s_07 l_07 model e_63)
(audit-event c_07 s_07 l_07 score e_64)
(audit-event c_07 s_07 l_07 selection e_65)
(audit-confound c_07 s_07 model-weight e_66)
!(test (collapse (slot-review &self c_07))
       ((Critic c_07 s_07 l_07 rejected ((Counterevidence model-weight e_66)))))
!(test (collapse (slot-linked &self c_07)) ())

;; An output-ranking loop must not be interpreted as input prompt optimization.
(audit-case c_08)
(audit-event c_08 s_08 outside candidate e_71)
(audit-event c_08 s_08 l_08 mutation e_72)
(audit-event c_08 s_08 l_08 model e_73)
(audit-event c_08 s_08 l_08 score e_74)
(audit-event c_08 s_08 l_08 selection e_75)
(audit-confound c_08 s_08 model-output e_76)
!(test (collapse (slot-review &self c_08))
       ((Critic c_08 s_08 l_08 rejected ((Counterevidence model-output e_76)))))

;; Outside-loop evaluations cannot supply a loop witness.
(audit-case c_09)
(audit-event c_09 s_09 outside candidate e_81)
(audit-event c_09 s_09 outside model e_82)
(audit-event c_09 s_09 outside score e_83)
!(test (collapse (slot-review &self c_09))
       ((Critic c_09 unresolved no-connected-discovery)))

;; A candidate selection alone cannot establish candidate variation.
(audit-case c_0a)
(audit-event c_0a s_0a outside candidate e_91)
(audit-event c_0a s_0a l_0a model e_92)
(audit-event c_0a s_0a l_0a score e_93)
(audit-event c_0a s_0a l_0a selection e_94)
!(test (collapse (slot-review &self c_0a))
       ((Critic c_0a s_0a l_0a unresolved missing-mutation)))
!(test (collapse (slot-review &self c_ff)) ((Critic c_ff unknown-case)))

!(test (collapse (slot-result &self c_01))
       ((AuditResult c_01 linked
          (Discoveries ((Discoverer c_01 s_01 l_01 (Premises e_01 e_03 e_04))))
          (Reviews ((Critic c_01 s_01 l_01 linked-search-structure
                     (Premises e_01 e_02 e_03 e_04 e_05)))))))
!(test (collapse (slot-result &self c_02))
       ((AuditResult c_02 unresolved
          (Discoveries ((Discoverer c_02 s_02 l_02 (Premises e_11 e_12 e_13))))
          (Reviews ((Critic c_02 s_02 l_02 unresolved missing-mutation-and-selection))))))
!(test (collapse (slot-result &self c_ff))
       ((AuditResult c_ff unknown-case (Discoveries ()) (Reviews ((Critic c_ff unknown-case))))))
