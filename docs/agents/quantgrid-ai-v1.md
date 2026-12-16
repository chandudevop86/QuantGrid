# QuantGrid AI V1 gateway

Internal Python library only; no new public endpoint or execution tools.
Default: loopback Ollama, model llama3 (override QUANTGRID_OLLAMA_MODEL).
Cloud fallback requires both QUANTGRID_LLM_ALLOW_CLOUD=true and explicit
allow_cloud=True on analyze, plus QUANTGRID_OPENAI_MODEL and OPENAI_API_KEY.
Only pass approved non-sensitive prompts to cloud. Legacy generate is local-only.
Provider output is untrusted advisory text, never an execution authorization.
Offline tests: cd services/ai-agent-service && python -m unittest discover -s tests -p test_llm.py
Existing RAG embeddings and vector store are not integrated or secured by this
gateway; do not expose them until separate review. No live trading changes.
Model availability, host capacity, network policy and integration compatibility
require validation before deployment. Request timeouts are not total wall-clock
deadlines. No production deployment in this phase.
