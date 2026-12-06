;; The accessor validates IDs and reads only completed local audit output.
;; It does not evaluate transcript text or start paid model calls.
!(import! &self (library Omega ./experiments/token_slots/token_slot_audit.py))

(skill token-slot-audit-case
       "Read a completed passive token-search audit by its c_<hex> case ID; returns saved Discoverer/Critic proof records, not a fresh run"
       (case_id))

(= (token-slot-audit-case $case-id)
   (py-call (token_slot_audit.case_report $case-id)))
