| metric | naive baseline | rule extractor |
|---|---|---|
| mention_precision | 0.9222 | 1.0 |
| mention_recall | 0.9912 | 1.0 |
| mention_f1 | 0.9552 | 1.0 |
| mention_f1_min_run | 0.9106 | 1.0 |
| negative_flag_acc | 0.9275 | 1.0 |
| order_exact | 0.3412 | 1.0 |
| citation_precision | 0.8975 | 1.0 |
| citation_recall | 0.8975 | 1.0 |
| claim_accuracy | 0.8764 | 1.0 |
| claim_critical_errors | 0 | 0 |
| missed_contradictions | 79 | 0 |
| answer_share_error | 0.0641 | 0.0 |
| answer_share_error_max | 0.1785 | 0.0 |

First held-out set (its failures drove the v2 fixes, so it is no longer held out):

| metric | naive | rules |
|---|---|---|
| mention_precision | 1.0 | 1.0 |
| mention_recall | 1.0 | 1.0 |
| mention_f1 | 1.0 | 1.0 |
| negative_flag_acc | 0.8749 | 1.0 |
| citation_precision | 1.0 | 1.0 |
| citation_recall | 0.4364 | 1.0 |
| claim_accuracy | 0.7229 | 1.0 |
| claim_critical_errors | 0 | 0 |
| missed_contradictions | 156 | 0 |

Second held-out set, written after the fixes and run once (no changes made in response):

| metric | naive | rules |
|---|---|---|
| mention_precision | 1.0 | 1.0 |
| mention_recall | 1.0 | 0.9508 |
| mention_f1 | 1.0 | 0.9748 |
| negative_flag_acc | 0.8729 | 0.9369 |
| citation_precision | 1.0 | 1.0 |
| citation_recall | 1.0 | 1.0 |
| claim_accuracy | 0.0 | 0.497 |
| claim_critical_errors | 0 | 0 |
| missed_contradictions | 169 | 90 |
