# Restaurant Coach implementation
1. Add failing tests for saved restaurant search, goal context, paid actions/auth/replay, untrusted citation and photo handling.
2. Add small provider adapter using existing OpenAI photo transport and bounded web search; no calls during tests.
3. Register private routes and link dashboard and meal screen. Use ledger snapshots and current goals; reuse add action; no new schema, package or env keys.
4. Run targeted/full tests and authenticated local HTTP preview. Stop before commit/push/deploy for Tracy's approval.
