# AI Ops / MCP extension

JSON event records are published to Redis Streams. A production MCP copilot should expose read-only tools `query_logs`, `query_metrics`, and `get_trace(correlation_id)`. For a checkout spike at 20:03, correlate checkout error rate and p95 with inventory 409/503, payment webhook failures, Redis latency and matching correlation IDs. Return evidence, likely cause and confidence; do not auto-remediate. Add OpenTelemetry + Loki/Tempo for centralized logs and traces.
