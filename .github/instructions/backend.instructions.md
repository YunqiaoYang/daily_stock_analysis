---
applyTo: "main.py,server.py,src/**/*.py,data_provider/**/*.py,api/**/*.py,bot/**/*.py,tests/**/*.py"
---

# Backend Instructions

- Preserve current pipeline boundaries and reuse existing services, repositories, schemas, and fallback logic instead of creating parallel paths.
- Changes touching config, CLI flags, schedule semantics, API behavior, auth, or report payloads must sync `.env.example` and assess Web/Desktop compatibility.
- Changes in `data_provider/` must preserve provider priority, normalization behavior, timeout/retry expectations, and graceful degradation.
- Trading logic changes must keep `algorithm_signal` authoritative in runtime code, not only in prompts. If LLM output conflicts with `SignalEngine`, align the main result to the algorithm signal or persist a traceable `llm_override`.
- New learning, position sizing, or quality-monitoring paths must use v2 P&L backtest metrics by default; v1 direction/keyword metrics are legacy compatibility only.
- Kelly sizing must use win rate plus separate average win/loss inputs. Do not substitute aggregate average return for average win.
- If capital flow, sector sentiment, macro, or microstructure data is claimed to improve decisions, wire it into `SignalContext`, SignalEngine rules, backtest monitoring, or portfolio risk metrics rather than prompt text alone.
- Prefer `./scripts/ci_gate.sh` when feasible; otherwise run `python -m py_compile` on changed files plus the closest deterministic tests.
- Do not let a single provider, notification channel, or optional integration failure break the main analysis flow unless the requirement explicitly demands fail-fast behavior.
