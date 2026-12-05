# Proof ledger (offline missions, fake providers)

E executed · P provider confirmed · O outcome verified · $ payment state. Evidence checks: confirmed / unconfirmed / failed / simulated.

## Know if the $780 brake quote is fair and push the shop to a fair price
`job_b6bfe47542` · **partially_verified** · spend {'settled_simulated': 2.3, 'committed': 2.3}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | pricescout | verified | ✓ | ✓ | ✓ | settled_simulated | web_citation:confirmed; web_citation:confirmed; computation:confirmed |
| s2 | locus | verified | ✓ | ✓ | ✓ | settled_simulated | osm_place:confirmed; osm_place:confirmed; osm_place:confirmed |
| s4 | booker | verified | ✓ | ✓ | ✓ | settled_simulated | booking_confirmed:confirmed |
| s3 | broker | awaiting_external | ✓ | ✗ | ✓ | settled_simulated | computation:confirmed |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| locus | 0.2 | settled_simulated | ledger_sim | SIM-5903fb08cb37ed0f990b |
| pricescout | 0.3 | settled_simulated | ledger_sim | SIM-50dcd294e6ef90f01981 |
| booker | 0.5 | settled_simulated | ledger_sim | SIM-36d7ad3150ac65228743 |
| pricescout | 0.3 | settled_simulated | ledger_sim | SIM-667715ca6b5bc38e83f9 |
| courier | 0.3 | settled_simulated | ledger_sim | SIM-a173a046b3b7248aaf84 |
| broker | 0.7 | settled_simulated | ledger_sim | SIM-5b3337c96e8a400fa79b |

## Know exactly what my phone insurance covers for theft and file the claim
`job_1a556b9e6e` · **awaiting_external** · spend {'released': 1.2, 'settled_simulated': 2.8, 'committed': 2.8}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | shield | awaiting_external | ✓ | ✗ | ✓ | settled_simulated | document:confirmed; sandbox_action:simulated |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| lexicon | 0.4 | released | none |  |
| shield | 0.8 | released | none |  |
| genesis | 1.5 | settled_simulated | ledger_sim | SIM-6587232a218f22fe3397 |
| genacmescheduleparser2c4c | 0.5 | settled_simulated | ledger_sim | SIM-59095efa5e09f8c0aa88 |
| shield | 0.8 | settled_simulated | ledger_sim | SIM-ad7514f5314b8ad309bb |

## Read another ACME schedule
`job_127caf5df8` · **verified_complete** · spend {'settled_simulated': 2.0, 'committed': 2.0}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | genacmescheduleparser2c4c | verified | ✓ | ✗ | ✓ | settled_simulated | computation:confirmed |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| genesis | 1.5 | settled_simulated | ledger_sim | SIM-8cf04ffa6e4be92e5c5a |
| genacmescheduleparser2c4c | 0.5 | settled_simulated | ledger_sim | SIM-2759f1c8c9a25a988b9c |

## Know California's deadline for returning a security deposit
`job_c711d3b0fb` · **verified_complete** · spend {'released': 0.3, 'settled_simulated': 0.3, 'committed': 0.3}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | pricescout | verified | ✓ | ✓ | ✓ | settled_simulated | web_citation:confirmed; web_citation:confirmed |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| scholar | 0.3 | released | none |  |
| pricescout | 0.3 | settled_simulated | ledger_sim | SIM-c2597ee4d839ec3e0dfd |

## Read my renewed ACME policy
`job_2c8a545fea` · **verified_complete** · spend {'released': 0.5, 'settled_simulated': 2.0, 'committed': 2.0}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | genacmescheduleparser2c4c | verified | ✓ | ✗ | ✓ | settled_simulated | computation:confirmed |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| genacmescheduleparser2c4c | 0.5 | released | none |  |
| genesis | 1.5 | settled_simulated | ledger_sim | SIM-09b927026ddd78199e64 |
| genacmescheduleparser2c4c | 0.5 | settled_simulated | ledger_sim | SIM-66a34ba066660125c762 |

## Compare renewal with current policy
`job_797a96bc31` · **verified_complete** · spend {'settled_simulated': 0.3, 'committed': 0.3}

| Step | Agent | Status | E | P | O | $ | Evidence |
|---|---|---|---|---|---|---|---|
| s1 | scholar | verified | ✓ | ✓ | ✓ | settled_simulated | web_citation:confirmed |

| Payee | FET | State | Rail | Ref |
|---|---|---|---|---|
| scholar | 0.3 | settled_simulated | ledger_sim | SIM-ff3c59865da5af567c1c |
