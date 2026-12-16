# Dial-a-ride race protocol

This comparison uses generated dial-a-ride instances from the vrp-craft benchmark generator. Each of the overlap, tight and clustered families has one blind instance at 3, 16, 45 and 90 requests. The cases share fixed seeds across both budgets. Candidate order is seeded per case, and each method uses one worker. The checked witness from the generator seeds both methods. OR-Tools uses a conservative integer-time surrogate and the native call uses continuous Euclidean time. Both are scored in original units by the same independent validator.

Reserve the larger of 0.3 seconds and 5% of each nominal budget for final checking and overhead. Record a missing plan, rejection or overrun separately and retain the checked floor. At three requests the benchmark's exhaustive solver supplies the exact optimum. For larger cases the yardstick takes the larger of the Euclidean minimum spanning tree bound and half the sum of the two shortest incident legs at each mandatory service vertex. This bound relaxes pairing, time and fleet constraints.

A clear native win requires no invalid, missing or late native answers, at least 0.3% lower mean cost with an entirely positive paired bootstrap interval on the gains averaged within each case across budgets, and a positive mean gain at each budget. Ties within 1e-7 travel units count as zero. Use the comparison only to decide whether the dial-a-ride API guide joins OR-Tools in the portfolio.

```sh
taskset -c 2,3 python -B examples/race_darp.py \
  --vrp-source /path/to/vrp-craft --jobs 2 > evidence/darp-race.jsonl
```
