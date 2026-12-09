# Design review, 2026-12-08

An eight-agent review of the first RunPilot design, checked against Risk of Rain 2 1.5.1 (Steam build 26929763). Its corrections are folded into `docs/superpowers/specs/2026-12-08-runpilot-design.md` and `docs/PROTOCOL.md`. Local paths are written as `%USERPROFILE%`; profile names and Steam ids are removed.

| File | What it holds |
|---|---|
| `api_summary.txt` | how the game members were checked (ilspycmd and Cecil on today's DLLs) |
| `api_members_ok.json` | members that exist exactly as the design uses them |
| `api_members_differs.json` | members that exist with a different shape, and the fix |
| `api_members_unverified.json` | members still to check; `GameMembers.cs` rows cover them at build time |
| `proof_summary.txt`, `proof_facts.json` | facts behind the Ancient Scepter REX flower round: the flower's timings, the patch's startup lines, the issue states |
| `safety_summary.txt`, `safety_findings.json`, `safety_verified.json` | the safety red team's findings and the verdict on each |
| `builder.json` | the builder check: questions a builder would ask, and where the design answers them |
