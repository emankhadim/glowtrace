# Public live demo: UI + event hub + a real agent run every few minutes.
# Works on Hugging Face Spaces (Docker), Render, Railway, Fly.io.
# Set secrets: LLM_BASE_URL, LLM_API_KEY, LLM_MODEL, GLOWTRACE_TOKEN
FROM python:3.12-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir . openai
ENV GLOWTRACE_HOST=0.0.0.0 PORT=7860 DEMO_EVERY=300
EXPOSE 7860
CMD glowtrace serve & \
    sleep 2 && export GLOWTRACE_URL="ws://localhost:${PORT}/ws" && \
    while true; do python examples/real_agents.py || true; sleep "$DEMO_EVERY"; done
