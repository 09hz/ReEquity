# Research Loop Feedback — research_loop_df95ec9bbb48

Research/simulation only. No broker calls or live orders.

## Role in the system

Research Loop is the research manager. Auto Lab is an experiment worker. The loop decides what to test, evaluates outcomes, stores results, and writes lessons for the next iteration.

- Theme: `AI infrastructure semiconductors`
- Symbols: `AMD, NVDA`
- Status: `PASS`
- Candidates tested: `3`
- Survivors: `1`
- Quant persist: `PASS: inserted 17 typed research rows`

## Top candidates

- **Volatility Compression v1** `PASS` score `58.49` avg_sharpe `0.3118` drawdown `-0.1824` trades `16` universe_pass `0.5` wf_sharpe `0.2557`
  - Parameters: `{"atr_quantile": 0.3675, "breakout_window": 29, "compression_window": 14, "simulation_only": true, "variant": 0, "volume_filter": true}`
- **Momentum Breakout v1** `REJECT` score `51.66` avg_sharpe `1.1126` drawdown `-0.2142` trades `35` universe_pass `0.0` wf_sharpe `0.9123`
  - Rejection reasons: aggregate_drawdown_limit_breach, weak_universe_robustness
  - Parameters: `{"atr_stop": 2.14, "entry_z": 1.284, "exit_z": 0.214, "lookback": 20, "simulation_only": true, "variant": 0, "volume_filter": true}`
- **Trend Pullback v1** `REJECT` score `41.58` avg_sharpe `0.7039` drawdown `-0.3859` trades `5` universe_pass `0.0` wf_sharpe `0.5772`
  - Rejection reasons: aggregate_drawdown_limit_breach, weak_universe_robustness
  - Parameters: `{"atr_stop": 2.688, "fast_ma": 18, "pullback_pct": 0.0448, "rsi_floor": 40, "simulation_only": true, "slow_ma": 98, "variant": 0}`

## Lessons for next loop

- Strengthen hypothesis: `volatility_compression` showed proxy robustness with universe pass rate `0.5` and score `58.49`.
- Avoid/rework candidates that trigger `aggregate_drawdown_limit_breach`; seen `2` times this loop.
- Avoid/rework candidates that trigger `weak_universe_robustness`; seen `2` times this loop.

## Next recommended action

- Run real BackTestEngine adapter for the top survivor candidates, then walk-forward validation.

## Guardrail

- Do not treat proxy scores as trade signals. Use them only to prioritize further research.
