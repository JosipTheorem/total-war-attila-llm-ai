"""Module entrypoint for `python -m ai_agent.ollama_agent`."""

from .client import main

if __name__ == "__main__":
    raise SystemExit(main())
