---
name: research-swarm
description: Coordinate independent research agents and branch/prune hypotheses; use for discovery and stage transitions.
---

# research-swarm

Read AGENTS.md and state/STATUS.md. Assign independent questions and distinct output paths to literature_scout, architecture_scout, and novelty_reviewer. Keep a hypothesis register: ID, proposed mechanism, observation, prior art, falsifier, feasibility, risk, expected information gain, status. Ask agents to return evidence and limitations, not consensus. Reconcile conflicting results and record decisions; prune duplicates. Do not launch GPU work in discovery. Checkpoint after each batch and select the next most informative task rather than increasing agent count. Output research/decision-log.md and update STATUS.md.
