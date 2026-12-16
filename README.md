# Blackwell Autonomous Lab — starter kit

The first research cycle is complete. The [technical report](reports/TECHNICAL_REPORT.md) covers sparse FP16 MMA cancellation and the cache-replay replication. The [evidence index](results/README.md) links the raw measurements and reproducible commands. See [independent verification](reports/verification.md), the [autonomy report](reports/AUTONOMY_REPORT.md), and [current state](state/STATUS.md).

This is a separate project for a largely agent-directed research study on a Windows RTX 5060 Laptop GPU (8 GB). No technical hypothesis is predetermined. The previous project is context, not a task list. The starter kit does not execute any experiments or change system settings.

## Setup (PowerShell, non-administrator)
1. Extract the archive to a new local directory outside OneDrive, e.g. `C:\Research\blackwell-autonomous-lab` (choose a directory you can write to). Open that folder in local Codex, not a hosted cloud workspace.
2. Use the project checkout configured for `https://github.com/SwaRad69/Xqc_inspired_research`. From the root, clone `https://github.com/SwaRad69/blackwell-gemm-research.git` into `references/prior-work` manually, or copy an existing local clone there. Keep the prior checkout unchanged. Follow the Git checkpoint policy in `AGENTS.md` for commits and pushes.
3. Verify `.codex/config.toml` and `.agents/skills/` exist. Trust only this project if prompted after reviewing its files. Restart the local client if skill or agent discovery fails. Select GPT-6.2 Sol High if your account and client expose it; the config does not force a model ID.
4. Use the workspace sandbox, no automatic escalation, no admin privileges, and indexed built-in search. Verify the effective permission profile, model, and reasoning effort in the client before starting research. In the CLI, `/status` shows the active session settings and `/debug-config` shows the configuration layers. If an installed CUDA compiler, telemetry utility or dependency cannot run in the sandbox, record the blocker; do not disable the sandbox. Review and approve specific changes yourself if needed.
5. Paste `prompts/00-setup.txt` into Codex. It only checks setup and performs a no-load GPU preflight. Do not start research until the report is reviewed. Later use the other three prompts in order (new sessions if appropriate).

CLI alternative (from root): `codex --sandbox workspace-write --ask-for-approval never`.
Use `/goal` with a stage prompt if your client/model supports Goal mode. `never` disables permission prompts and escalation, not the sandbox. The shell has no outbound network in this preset; indexed web search is a separate capability. If indexed search cannot access a source, record it or retrieve it manually. Do not grant blanket network access to downloaded code.

## Scope and caveats
The config and policy are conservative defaults. Stage 00 must check the effective configuration, write boundaries, and telemetry. Before the first GPU workload, implement and validate a watchdog with process-tree termination and fail-closed telemetry. All GPU jobs must be serialized. No firmware/driver/system modifications, privilege escalation, or unattended stress tests. Do not treat a 24-hour overall research budget as permission for 24 hours of continuous GPU load.

## Files
- `AGENTS.md` mandatory project policy and workflow
- `.agents/skills/` seven reusable workflows
- `.codex/agents/` six specialist definitions
- `.codex/config.toml` project-local defaults
- `prompts/` four stage prompts
- `state/` checkpoint and intervention log templates
- `research/` literature, hypotheses, and experiment records
- `experiments/`, `results/`, `reports/` future work

Official documentation: https://learn.chatgpt.com/docs/build-skills ; https://learn.chatgpt.com/docs/agent-configuration/subagents ; https://learn.chatgpt.com/docs/agent-approvals-security ; https://learn.chatgpt.com/docs/long-running-work
